(ns hongchuang.askdata.dm
  "达梦 (DM8) 的 JDBC 通道 (智治引擎 M1)。

   达梦的 Python 驱动 dmPython 不在 PyPI 上, 也没有 macOS/ARM 发行包; 官方 JDBC 驱动
   com.dameng/DmJdbcDriver18 在 Maven Central。因此达梦侧的连接与语句执行由 Core 进程用 JDBC
   承担, AI Plane 的达梦连接器 (services/ai/askdata/connectors/dameng.py) 通过
   /api/internal/v1/dm/* 把语句代理过来 —— 元数据组装与方言判断仍留在连接器里, 这里只管驱动与执行。

   通道只服务达梦, 且不承诺“任意 SQL 都能跑”:
     * 共享令牌校验 + 只接受本机 (或 ASKDATA_INTERNAL_PEERS 显式配置的来源地址);
     * 读语句仅 SELECT / WITH, 写语句仅 CREATE TABLE / CREATE INDEX / COMMENT ON, 禁止多语句拼接;
     * 非 writable 会话在数据库层面设为只读事务 (达梦服务端会拒绝写);
     * 开会话、执行写语句、被白名单拦截都写审计日志。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.secrets :as secrets]
   [jsonista.core :as json])
  (:import
   (java.sql Connection DriverManager PreparedStatement ResultSet ResultSetMetaData Types)
   (java.util Properties UUID)))

(def driver-class "dm.jdbc.driver.DmDriver")
(def default-port 5236)
(def max-rows 20000)
(def ^:private read-timeout-seconds 30)
(def ^:private session-idle-ms 600000)

(defn- fail [status code message]
  (throw (ex-info message {:status status :code code})))

;; ============================================================ 语句白名单
(def ^:private read-prefix-re #"(?iu)^\s*(SELECT|WITH)\b")
(def ^:private ddl-prefix-re #"(?iu)^\s*(CREATE\s+TABLE|CREATE\s+(UNIQUE\s+)?INDEX|COMMENT\s+ON\s+(TABLE|COLUMN|INDEX))\b")
(def ^:private forbidden-re #"(?i)\b(DROP|TRUNCATE|DELETE|UPDATE|INSERT|ALTER|GRANT|REVOKE|MERGE|LOAD|COPY|CALL|EXECUTE|SHUTDOWN)\b")

(defn- strip-literals
  "把字符串与标识符字面量的内容抹成空格, 使关键字检查不被字面量里的词误触发。"
  ^String [^String s]
  (:out (reduce (fn [{:keys [out quote]} c]
                  (cond
                    (nil? quote) (if (or (= c \') (= c \") (= c \`))
                                   {:out (str out " ") :quote c}
                                   {:out (str out c) :quote nil})
                    (= c quote) {:out (str out " ") :quote nil}
                    :else {:out (str out " ") :quote quote}))
                {:out "" :quote nil} s)))

(defn- check-statement
  "mode: :read 只允许查询; :ddl 只允许建表 / 建索引 / 注释。"
  [mode sql]
  (when (str/blank? sql) (fail 422 "dm.empty_statement" "空语句"))
  (let [bare (strip-literals sql)]
    (when (not= -1 (.indexOf bare ";"))
      (fail 422 "dm.multi_statement" "达梦通道一次只允许执行一条语句"))
    (when-let [hit (re-find forbidden-re bare)]
      ;; 正则带捕获组, re-find 返回 [匹配 组], 取第一项才是关键字本身
      (fail 422 "dm.forbidden_word" (str "达梦通道禁止的关键字: " (str/upper-case (if (string? hit) hit (first hit))))))
    (let [re (if (= mode :read) read-prefix-re ddl-prefix-re)]
      (when-not (re-find re sql)
        (fail 422 (if (= mode :read) "dm.read_only" "dm.statement_not_allowed")
              (if (= mode :read)
                "达梦查询通道只允许 SELECT / WITH 语句"
                "达梦执行通道只允许 CREATE TABLE / CREATE INDEX / COMMENT ON"))))
    sql))

(defn- positional
  "把 dmPython 风格的 :name 参数改写成 JDBC 的 ? 占位符 (跳过字面量), 返回 [sql 值序列]。"
  [^String sql params]
  (let [np (reduce-kv (fn [m k v] (assoc m (name k) v)) {} (or params {}))
        len (count sql)]
    (loop [i 0 quote nil acc (transient []) names (transient [])]
      (if (>= i len)
        [(apply str (persistent! acc)) (persistent! names)]
        (let [c (.charAt sql i)]
          (if quote
            (recur (inc i) (when-not (= c quote) quote) (conj! acc c) names)
            (cond
              (or (= c \') (= c \") (= c \`))
                (recur (inc i) c (conj! acc c) names)
              (and (= c \:) (< (inc i) len) (Character/isLetter (.charAt sql (inc i))))
                (let [j (loop [k (inc i)]
                          (if (and (< k len)
                                   (or (Character/isLetterOrDigit (.charAt sql k)) (= \_ (.charAt sql k))))
                            (recur (inc k)) k))
                      name (subs sql (inc i) j)]
                  (when-not (contains? np name) (fail 422 "dm.param_missing" (str "语句参数缺少: " name)))
                  (recur j nil (conj! acc \?) (conj! names (get np name))))
              :else (recur (inc i) nil (conj! acc c) names))))))))

(defn- set-param [^PreparedStatement ps idx v]
  (cond
    (nil? v) (.setNull ps idx Types/NULL)
    (string? v) (.setString ps idx v)
    (integer? v) (.setLong ps idx (long v))
    (number? v) (.setDouble ps idx (double v))
    :else (.setObject ps idx v)))

(defn- json-safe
  "把 JDBC 值转成可直接进 JSON 的标量: 日期/时间转 ISO 串, 大对象取文本, 二进制不回传。"
  [v]
  (cond
    (nil? v) nil
    (instance? String v) v
    (instance? Boolean v) v
    (instance? Integer v) (int v)
    (instance? Short v) (int v)
    (instance? Long v) (long v)
    (instance? Float v) (double v)
    (instance? Double v) (double v)
    (instance? java.math.BigDecimal v) (let [^java.math.BigDecimal d v]
                                         (if (zero? (.scale d)) (long d) (double d)))
    (instance? java.math.BigInteger v) (double v)
    (instance? java.sql.Timestamp v) (str (.toLocalDateTime ^java.sql.Timestamp v))
    (instance? java.sql.Date v) (str (.toLocalDate ^java.sql.Date v))
    (instance? java.sql.Time v) (str ^java.sql.Time v)
    (instance? java.time.LocalDateTime v) (str v)
    (instance? java.time.LocalDate v) (str v)
    (instance? java.sql.Clob v) (let [^java.sql.Clob c v] (.getSubString c 1 (min 65536 (.length c))))
    (instance? java.sql.Blob v) nil
    (instance? java.sql.Array v) nil
    (bytes? v) nil
    :else (str v)))

(defn- read-result [^ResultSet rs]
  (let [^ResultSetMetaData md (.getMetaData rs)
        n (.getColumnCount md)
        columns (mapv #(.getColumnLabel md %) (range 1 (inc n)))]
    (loop [rows (transient []) i 0]
      (if (and (< i max-rows) (.next rs))
        (recur (conj! rows (mapv #(.getObject rs %) (range 1 (inc n)))) (inc i))
        (let [out (persistent! rows)]
          {:columns columns
           :rows (mapv (partial mapv json-safe) out)
           :row_count (count out)
           :truncated (boolean (and (= i max-rows) (.next rs)))})))))

;; ============================================================ 会话句柄
(def ^:private sessions (atom {}))

(defn- close-quietly [^Connection c]
  (try (.close c) (catch Exception _ nil)))

(defn- sweep! []
  (let [now (System/currentTimeMillis)]
    (doseq [[h s] @sessions :when (> (- now (:at s)) session-idle-ms)]
      (swap! sessions dissoc h)
      (close-quietly (:conn s))
      (log/info "达梦通道: 回收空闲会话" h))))

(defn- sess [handle]
  (or (get @sessions handle)
      (fail 410 "dm.session_expired" "达梦连接会话已过期, 请重新连接")))

(defn- touch! [handle]
  (swap! sessions update handle assoc :at (System/currentTimeMillis)))

(defn session-count [] (count @sessions))

;; ============================================================ 连接
(defn- jdbc-url [{:keys [host port database]}]
  (let [hs (or (some-> host str/trim not-empty) "localhost")
        pt (or (some-> port str parse-long) default-port)
        schema (some-> database str/trim not-empty)]
    (str "jdbc:dm://" hs ":" pt
         (when schema (str "?schema=" (java.net.URLEncoder/encode schema "UTF-8"))))))

(defn- by-code
  "按数据源编码从元数据取连接信息与密码 (密码在主密钥现场解密, 不经过网络)。"
  [{:keys [query-fn secrets]} tenant-id code]
  (let [row (query-fn :get-datasource-credential {:tenant_id tenant-id :code code})]
    (when-not row (fail 404 "datasource.not_found" (str "数据源不存在: " code)))
    (when-not (= "dameng" (:type row)) (fail 422 "dm.wrong_type" (str "数据源 " code " 不是达梦类型")))
    (let [conn (json/read-value (str (:conn row)) json/keyword-keys-object-mapper)]
      (assoc conn :password (when-let [^bytes blob (:secret_ciphertext row)]
                              (secrets/decrypt (:key secrets) blob (secrets/aad tenant-id code)))))))

(defn- connect [cfg timeout-ms writable]
  (try (Class/forName driver-class)
       (catch ClassNotFoundException _
         (fail 503 "driver.missing" (str "达梦 JDBC 驱动 " driver-class " 不在 classpath"))))
  (let [props (doto (Properties.)
                (.setProperty "user" (str (:user cfg)))
                (.setProperty "password" (str (or (:password cfg) ""))))
        _ (DriverManager/setLoginTimeout (max 1 (int (quot (or timeout-ms 10000) 1000))))
        ^Connection c (try (DriverManager/getConnection (jdbc-url cfg) props)
                          (catch Exception e
                            (fail 502 "dm.connect_failed" (str "达梦连接失败: " (ex-message e)))))]
    (try
      (doto c
        (.setAutoCommit (not writable))
        (.setReadOnly (not writable)))
      (catch Exception e
        (close-quietly c)
        (fail 500 "dm.session_setup_failed" (str "达梦会话初始化失败: " (ex-message e)))))))

;; ============================================================ 对外操作
(defn open!
  "建立达梦会话。{:code} 从元数据解析连接与密码; 否则用 {:conn :password} (保存前的连接测试)。"
  [deps tenant-id {:keys [code conn password timeout_ms writable]}]
  (sweep!)
  (let [cfg (if (some? code) (by-code deps tenant-id code) (some-> conn (assoc :password password)))
        _ (when (nil? cfg) (fail 422 "datasource.invalid" "缺少达梦连接信息"))
        _ (when-not (some-> (:host cfg) str/trim not-empty) (fail 422 "datasource.invalid" "达梦连接缺少 host"))
        w (boolean writable)
        c (connect cfg (or timeout_ms 10000) w)
        handle (str (UUID/randomUUID))]
    (swap! sessions assoc handle {:conn c :writable w :at (System/currentTimeMillis)
                                  :label (or (some-> code str) (:database cfg) (:host cfg))})
    {:handle handle :writable w :target "dameng" :session_count (count @sessions)}))

(defn query!
  "只读语句: {:columns [...] :rows [[...]]}, 行按列序排列 (与 Python 连接器的 fetchall 一致)。"
  [handle {:keys [sql params limit]}]
  (let [{:keys [conn]} (sess handle)
        sql' (check-statement :read sql)
        [text values] (positional sql' params)
        ^PreparedStatement ps (.prepareStatement ^Connection conn text)]
    (doseq [[i v] (map-indexed vector values)] (set-param ps (inc i) v))
    (.setMaxRows ps (long (min (or limit max-rows) max-rows)))
    (.setQueryTimeout ps read-timeout-seconds)
    (let [^ResultSet rs (.executeQuery ps)
          out (read-result rs)]
      (.close rs)
      (.close ps)
      (touch! handle)
      out)))

(defn foreign-keys!
  "通过当前 JDBC 会话读取表的声明外键，返回与连接器统一的七列结构。"
  [handle {:keys [schema table]}]
  (when-not (and (string? schema) (not (str/blank? schema)) (<= (count schema) 128)
                 (string? table) (not (str/blank? table)) (<= (count table) 128))
    (fail 422 "dm.invalid_metadata_target" "读取外键需要有效的 schema 和表名"))
  (let [{:keys [conn]} (sess handle)
        ^java.sql.DatabaseMetaData metadata (.getMetaData ^Connection conn)]
    (with-open [^ResultSet rs (.getImportedKeys metadata nil schema table)]
      (let [rows (loop [items []]
                   (if (.next rs)
                     (do
                       (when (>= (count items) max-rows)
                         (fail 422 "dm.metadata_too_many" "外键列数超过内部通道上限"))
                       (recur (conj items ["f" (.getString rs "FKTABLE_SCHEM")
                                           (.getString rs "FKTABLE_NAME") (.getString rs "FKCOLUMN_NAME")
                                           (.getString rs "PKTABLE_SCHEM") (.getString rs "PKTABLE_NAME")
                                           (.getString rs "PKCOLUMN_NAME")])))
                     items))]
        (touch! handle)
        {:rows rows}))))

(defn execute!
  "写语句 (建表 / 建索引 / 注释), 需 writable 会话; 由调用方 commit / rollback。"
  [handle {:keys [sql params]}]
  (let [{:keys [conn writable]} (sess handle)]
    (when-not writable (fail 403 "dm.session_read_only" "只读会话不能执行写语句"))
    (let [sql' (check-statement :ddl sql)
          [text values] (positional sql' params)
          ^PreparedStatement ps (.prepareStatement ^Connection conn text)]
      (doseq [[i v] (map-indexed vector values)] (set-param ps (inc i) v))
      (let [n (.executeUpdate ps)]
        (.close ps)
        (touch! handle)
        {:update_count (max n 0) :statement sql'}))))

(defn commit! [handle]
  (let [{:keys [conn]} (sess handle)]
    (.commit ^Connection conn)
    (touch! handle)
    {:committed true}))

(defn rollback! [handle]
  (let [{:keys [conn]} (sess handle)]
    (.rollback ^Connection conn)
    (touch! handle)
    {:rolled_back true}))

(defn close! [handle]
  (when-let [s (get @sessions handle)]
    (swap! sessions dissoc handle)
    (close-quietly (:conn s)))
  {:closed true :session_count (count @sessions)})

(defn audit-detail
  "给控制器的审计内容: 只记录目标与语句, 不记录密码。"
  [{:keys [code conn] :as _body}]
  (cond-> {:via "core.jdbc"}
    code (assoc :datasource code)
    conn (assoc :host (:host conn) :port (:port conn) :database (:database conn) :user (:user conn))))
