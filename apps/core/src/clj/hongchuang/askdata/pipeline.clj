(ns hongchuang.askdata.pipeline
  "拖拽编排与数据 API 自动发布 (智治引擎 M6, 指标6)。

  前端把画布上的节点/连线保存为 DAG (source → filter/select/join/aggregate/sort → output),
  Core 负责结构校验、编译成一条带 CTE 的跨源 SQL, 再交给 AI Plane 的 DuckDB 联邦引擎执行。
  发布时把编译结果与编排图冻结为快照, 对外暴露 /api/open/v1/<slug>; 编辑编排不会影响已发布版本。

  安全边界:
  * 编排只能引用当前用户角色已授权的数据源;
  * 筛选条件是受白名单约束的表达式, 节点配置经过结构化校验后才会拼进 SQL;
  * 对外 API 使用 Bearer 令牌 (库里只存 SHA-256), 调用按发布者权限执行并写审计。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [clojure.walk :as walk]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.federation :as federation]
   [hongchuang.askdata.lineage :as lineage]
   [hongchuang.askdata.semantic.workspace :as ws]
   [integrant.core :as ig]
   [jsonista.core :as json])
  (:import
   (java.nio.charset StandardCharsets)
   (java.security MessageDigest SecureRandom)))

(def tenant-id 1)
(def code-re #"^[a-z][a-z0-9_]{1,30}$")
(def slug-re #"^[a-z][a-z0-9_-]{1,48}$")
(def pipeline-statuses #{"draft" "active" "disabled"})
(def api-statuses #{"published" "disabled"})
(def node-types #{"source" "logical_view" "filter" "quality" "select" "derive" "deduplicate"
                  "join" "aggregate" "sort" "output"})
(def param-types #{"string" "integer" "number" "boolean"})
(def max-rows-limit 5000)
(def reserved-slugs #{"docs" "openapi.json" "openapi"})

(def ^:private mapper (json/object-mapper {:encode-key-fn true}))
(def ^:private rng (SecureRandom.))

(defn- ->json [x] (json/write-value-as-string x mapper))
(defn- <-json [s] (when (some? s) (json/read-value s json/keyword-keys-object-mapper)))
(defn- fail [status code message]
  (throw (ex-info message {:status status :code code})))
(defn- text [x] (some-> x str str/trim not-empty))
(defn- clamp [x lo hi default]
  (let [n (try (long (or x default)) (catch Exception _ default))]
    (max lo (min hi n))))
(defn- split-csv [s]
  (cond
    (nil? s) []
    (coll? s) (vec s)
    :else (vec (remove str/blank? (str/split s #",")))))
(defn- pg-array [xs]
  (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))

(defn- audit! [query-fn user action id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "data_pipeline"
                     :object_id (some-> id str) :detail (->json detail) :trace_id nil}))

;; ---------------------------------------------------------------- 令牌
(defn- hex [^bytes bs]
  (apply str (map #(format "%02x" (bit-and % 0xff)) bs)))

(defn- token-hash [^String token]
  (hex (.digest (MessageDigest/getInstance "SHA-256")
                (.getBytes token StandardCharsets/UTF_8))))

(defn- new-token []
  (let [bs (byte-array 24)]
    (.nextBytes ^SecureRandom rng bs)
    (str "ask_" (hex bs))))

(defn- token-prefix [^String token]
  (subs token 0 (min 12 (count token))))

(defn- token-valid? [token stored]
  (and (string? token) (string? stored)
       (MessageDigest/isEqual (.getBytes (token-hash token) StandardCharsets/UTF_8)
                              (.getBytes ^String stored StandardCharsets/UTF_8))))

;; ---------------------------------------------------------------- 图结构
(defn- graph-error! [msg] (fail 422 "pipeline.graph" msg))

(defn normalize-graph
  "把 HTTP/DB 中的图规范为 {:nodes [{:id :type :x :y :config}] :edges [...]}。"
  [g]
  (let [g (cond
            (string? g) (<-json g)
            (nil? g) {}
            :else g)
        g (walk/keywordize-keys g)]
    (-> g
        (update :nodes #(vec (or % [])))
        (update :edges #(vec (or % [])))
        (update :nodes
                (fn [nodes]
                  (mapv (fn [n]
                          (-> n
                              (update :id str)
                              (update :type str)
                              (update :config #(or % {}))
                              (update :x #(double (or % 40)))
                              (update :y #(double (or % 40)))))
                        nodes)))
        (update :edges
                (fn [edges]
                  (mapv (fn [i e]
                          (let [e (update e :id str)]
                            (cond-> e
                              (str/blank? (str (:id e))) (assoc :id (str "e" i)))))
                        (range) edges))))))

(defn- validate-graph! [graph]
  (let [nodes (vec (:nodes graph))
        edges (vec (:edges graph))
        by-id (into {} (map (juxt :id identity)) nodes)
        ins (group-by :target edges)
        outs (group-by :source edges)]
    (when (empty? nodes) (graph-error! "请至少拖入一个数据源节点"))
    (when-not (= (count nodes) (count by-id)) (graph-error! "节点 ID 重复"))
    (doseq [n nodes]
      (when-not (contains? node-types (:type n))
        (graph-error! (str "未知节点类型: " (:type n)))))
    (doseq [e edges]
      (when-not (and (by-id (:source e)) (by-id (:target e)))
        (graph-error! "连线引用了不存在的节点"))
      (when (= (:source e) (:target e))
        (graph-error! "节点不能连接到自己")))
    (let [outputs (filter #(= "output" (:type %)) nodes)]
      (when-not (= 1 (count outputs))
        (graph-error! "编排必须且只能有一个「输出」节点"))
      (doseq [n nodes]
        (let [i (count (get ins (:id n)))
              o (count (get outs (:id n)))
              t (:type n)]
          (case t
            ("source" "logical_view") (when (pos? i) (graph-error! (str "数据入口节点不能有输入: " (:id n))))
            "join" (when-not (= 2 i) (graph-error! (str "关联节点需要两个输入: " (:id n))))
            ("filter" "quality" "select" "derive" "deduplicate" "aggregate" "sort" "output")
            (when-not (= 1 i) (graph-error! (str t " 节点需要一个输入: " (:id n))))
            nil)
          (if (= "output" t)
            (when (pos? o) (graph-error! "输出节点不能有输出"))
            (when-not (= 1 o) (graph-error! (str "节点 " (:id n) " 只能有一条输出连线"))))))
      (let [join (first (filter #(= "join" (:type %)) nodes))]
        (when join
          (let [hs (keep :target_handle (get ins (:id join)))
                hs (remove str/blank? hs)]
            (when (and (seq hs) (not= #{"left" "right"} (set hs)))
              (graph-error! "关联节点的两个输入需分别标记 left / right")))))
      (let [output (first outputs)
            seen (volatile! #{})
            walk! (fn walk! [id]
                    (when-not (contains? @seen id)
                      (vswap! seen conj id)
                      (doseq [e (get ins id)] (walk! (:source e)))))]
        (walk! (:id output))
        (when-not (= (count @seen) (count nodes))
          (graph-error! "存在未连接到输出节点的节点, 或图中存在环路"))))
    graph))

;; ---------------------------------------------------------------- SQL 编译
(defn- valid-ident? [s]
  (boolean (and (string? s) (re-matches #"[A-Za-z_][A-Za-z0-9_$]*" s))))

(defn- quote-ident [s]
  (str "\"" (str/replace (str s) "\"" "\"\"") "\""))

(defn- column-ref! [x what]
  (let [s (str/trim (str x))
        parts (str/split s #"\.")]
    (when (or (empty? parts) (> (count parts) 2) (str/blank? s))
      (fail 422 "pipeline.column" (str what "不合法: " s)))
    (str/join "." (map (fn [p]
                         (cond
                           (= p "*") "*"
                           (valid-ident? p) (quote-ident p)
                           :else (fail 422 "pipeline.column" (str what "不合法: " s))))
                       parts))))

(defn- alias! [x what]
  (let [s (str/trim (str x))]
    (when (or (str/blank? s) (> (count s) 80) (re-find #"[\";\n\r\t]" s))
      (fail 422 "pipeline.alias" (str what "不合法: " s)))
    s))

(defn- split-lines [s]
  (->> (str/split (or s "") #"[\n,]")
       (map str/trim)
       (remove str/blank?)))

(defn- parse-columns! [text what]
  (let [items (split-lines text)]
    (when (empty? items) (fail 422 "pipeline.columns" (str "请填写" what)))
    (mapv (fn [line]
            (let [[expr as] (str/split line #"(?i)\s+as\s+" 2)]
              (cond
                (str/blank? (str expr)) (fail 422 "pipeline.columns" (str what "存在空列"))
                (= "*" (str/trim (str expr))) "*"
                :else (str (column-ref! expr what)
                           (when-not (str/blank? (str as))
                             (str " AS " (quote-ident (alias! as (str what "别名")))))))))
          items)))

(defn- check-condition! [cond]
  (let [s (str/trim (str cond))]
    (when (str/blank? s) (fail 422 "pipeline.condition" "请填写筛选条件"))
    (when (re-find #";|--|/\*|\*/" s)
      (fail 422 "pipeline.condition" "筛选条件不允许分号或注释"))
    (when (re-find #"(?i)\b(select|insert|update|delete|drop|create|alter|union|attach|copy|pragma|call|execute|into|from)\b" s)
      (fail 422 "pipeline.condition" "筛选条件只能包含列、常量与比较/逻辑运算"))
    (when-not (even? (count (filter #{\'} s)))
      (fail 422 "pipeline.condition" "筛选条件中的单引号未闭合"))
    (let [allowed? (fn [^Character ch]
                     (or (Character/isLetterOrDigit ch)
                         (contains? #{\space \_ \$ \. \, \( \) \= \< \> \! \+ \- \* \/ \% \' \:} ch)))]
      (when-not (every? allowed? s)
        (fail 422 "pipeline.condition" "筛选条件包含不支持的字符 (不允许双引号与分号)")))
    (let [depth (reduce (fn [d ch] (case ch \( (inc d) \) (dec d) d)) 0 s)]
      (when-not (zero? depth)
        (fail 422 "pipeline.condition" "筛选条件括号不匹配")))
    s))

(defn- parse-metrics! [text]
  (let [items (split-lines text)
        re #"(?i)^(sum|avg|min|max|count)\s*\(\s*(\*|[A-Za-z_][A-Za-z0-9_$]*)\s*\)\s*(?:as\s+(.+))?$"]
    (when (empty? items) (fail 422 "pipeline.metrics" "请至少填写一个聚合指标, 如 sum(amount) AS 销售额"))
    (mapv (fn [line]
            (let [[_ fn-name col as] (re-matches re line)]
              (when-not fn-name
                (fail 422 "pipeline.metrics"
                      (str "指标格式应为 sum(amount) AS 销售额: " line)))
              (let [as (or (when-not (str/blank? (str as)) (str/trim (str as)))
                           (str (str/lower-case fn-name) "_" (if (= col "*") "rows" col)))]
                (str (str/lower-case fn-name) "(" (if (= col "*") "*" (quote-ident col)) ")"
                     " AS " (quote-ident (alias! as "指标别名"))))))
          items)))

(defn- sort-ref! [x]
  (let [s (str/trim (str x))]
    (cond
      (= s "*") (fail 422 "pipeline.sort" "排序字段不能是 *")
      (re-matches #"[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*)?" s) (column-ref! s "排序字段")
      :else (quote-ident (alias! s "排序字段")))))

(defn- parse-sort! [text]
  (let [items (split-lines text)]
    (when (empty? items) (fail 422 "pipeline.sort" "请填写排序字段, 如 销售额 DESC"))
    (mapv (fn [line]
            (let [[_ col dir] (re-matches #"(?i)^(.+?)(?:\s+(asc|desc))?$" line)
                  dir (if (= "desc" (str/lower-case (or dir "asc"))) "DESC" "ASC")]
              (str (sort-ref! col) " " dir)))
          items)))

(defn- source-sql [config]
  (let [ds (text (:datasource config))
        schema (text (:schema_name config))
        table (text (:table config))]
    (when-not (valid-ident? ds) (fail 422 "pipeline.source" "请选择数据源"))
    (when (and schema (not (valid-ident? schema)))
      (fail 422 "pipeline.source" (str "schema 不合法: " schema)))
    (when-not (valid-ident? table)
      (fail 422 "pipeline.source" "请填写表名 (只允许字母、数字、下划线)"))
    (str "SELECT * FROM " (str/join "." (remove nil? [ds schema table])))))

(defn- logical-view-sql [config]
  (let [sql (text (:sql config)) sources (vec (remove str/blank? (:sources config)))]
    (when-not sql (fail 422 "pipeline.logical_view" "逻辑视图快照缺少 SQL"))
    (when (empty? sources) (fail 422 "pipeline.logical_view" "逻辑视图快照缺少数据源"))
    ;; 真正的 SELECT 白名单、参数和数据源引用仍由 federation-validate! 做最终校验。
    sql))

(defn- join-sql [config inputs]
  (let [how (case (str/lower-case (str (or (:how config) "inner")))
              "left" "LEFT JOIN" "right" "RIGHT JOIN" "inner" "JOIN"
              (fail 422 "pipeline.join" "关联方式只能是 inner / left / right"))
        lk (text (:left_key config)) rk (text (:right_key config))]
    (when-not (valid-ident? lk) (fail 422 "pipeline.join" "请填写左输入的关联键"))
    (when-not (valid-ident? rk) (fail 422 "pipeline.join" "请填写右输入的关联键"))
    (let [cols (if (str/blank? (str (:columns config)))
                 "*"
                 (str/join ", " (parse-columns! (:columns config) "关联输出列")))]
      (str "SELECT " cols " FROM " (:left inputs) " lft " how " " (:right inputs)
           " rgt ON lft." (quote-ident lk) " = rgt." (quote-ident rk)))))

(defn- aggregate-sql [config input]
  (let [groups (when-not (str/blank? (str (:group_by config)))
                 (mapv #(column-ref! % "分组字段") (split-lines (:group_by config))))
        metrics (parse-metrics! (:metrics config))]
    (str "SELECT " (str/join ", " (concat groups metrics)) " FROM " input
         (when (seq groups) (str " GROUP BY " (str/join ", " groups))))))

(defn- sort-sql [config input]
  (let [by (parse-sort! (:by config))
        limit (clamp (:limit config) 1 max-rows-limit 1000)]
    (str "SELECT * FROM " input " ORDER BY " (str/join ", " by) " LIMIT " limit)))

(defn- expression-and-alias [line]
  ;; Skip quoted literals and nested AS in casts. The alias may itself contain spaces.
  (let [tokens (re-matcher #"'(?:''|[^'])*'|[()]|(?i:\s+AS\s+)" line)]
    (loop [depth 0]
      (when (.find tokens)
        (let [token (.group tokens)]
          (cond
            (= "(" token) (recur (inc depth))
            (= ")" token) (recur (dec depth))
            (or (pos? depth) (str/starts-with? token "'")) (recur depth)
            :else [(subs line 0 (.start tokens)) (subs line (.end tokens))]))))))

(defn- derive-sql [config input]
  (let [lines (->> (str/split (or (:expressions config) "") #"\n")
                   (map str/trim) (remove str/blank?))
        expressions
        (mapv (fn [line]
                (let [[expr alias] (expression-and-alias line)]
                  (when (or (str/blank? (str alias)) (str/blank? (str expr)))
                    (fail 422 "pipeline.derive" (str "派生字段应为 表达式 AS 别名: " line)))
                  (str (check-condition! expr) " AS " (quote-ident (alias! alias "派生字段别名")))))
              lines)]
    (when (empty? expressions)
      (fail 422 "pipeline.derive" "请至少填写一个派生字段"))
    (str "SELECT *, " (str/join ", " expressions) " FROM " input)))

(defn- dedup-window [config]
  (let [keys (mapv #(column-ref! % "去重键") (split-lines (:keys config)))
        order (parse-sort! (:order_by config))]
    (when (empty? keys) (fail 422 "pipeline.deduplicate" "请至少填写一个去重键"))
    (str "row_number() OVER (PARTITION BY " (str/join ", " keys)
         " ORDER BY " (str/join ", " order) ") = 1")))

(defn- decision-condition [{:keys [type config]}]
  (case type
    ("filter" "quality") (check-condition! (:condition config))
    "deduplicate" (dedup-window config)
    nil))

(defn- node-sql [node inputs]
  (let [c (:config node)]
    (case (:type node)
      "source" (source-sql c)
      "logical_view" (logical-view-sql c)
      "filter" (str "SELECT * FROM " (:in inputs) " WHERE " (check-condition! (:condition c)))
      "quality" (str "SELECT * FROM " (:in inputs) " WHERE " (check-condition! (:condition c)))
      "select" (str "SELECT " (str/join ", " (parse-columns! (:columns c) "选择列"))
                    " FROM " (:in inputs))
      "derive" (derive-sql c (:in inputs))
      "deduplicate" (str "SELECT * FROM " (:in inputs) " QUALIFY " (dedup-window c))
      "join" (join-sql c inputs)
      "aggregate" (aggregate-sql c (:in inputs))
      "sort" (sort-sql c (:in inputs))
      "output" (str "SELECT * FROM " (:in inputs)
                    (when-let [condition (text (:condition c))]
                      (str " WHERE " (check-condition! condition))))
      (fail 422 "pipeline.graph" (str "未知节点类型: " (:type node))))))

(defn- declared-params [output]
  (let [items (vec (or (get-in output [:config :params]) []))
        params (mapv (fn [p]
                       (let [nm (text (:name p))
                             type (str/lower-case (str (or (text (:type p)) "string")))
                             default (:default p)]
                         (when-not (valid-ident? nm)
                           (fail 422 "pipeline.param" "参数名只能包含字母、数字、下划线"))
                         (when-not (contains? param-types type)
                           (fail 422 "pipeline.param" (str "参数 " nm " 的类型只能是 string/integer/number/boolean")))
                         {:name nm
                          :type type
                          :required (nil? default)
                          :default default
                          :description (or (text (:description p)) "")}))
                     items)]
    (when-not (= (count params) (count (distinct (map :name params))))
      (fail 422 "pipeline.param" "参数名重复"))
    params))

(defn- sql-params [sql]
  (set (map second (re-seq #"[:$]([A-Za-z_][A-Za-z0-9_]*)" sql))))

(defn compile-graph
  "把 DAG 编译成一条 CTE SQL; 返回 {:sql :sources :params}。"
  ([graph] (compile-graph graph nil))
  ([graph step-id]
  (validate-graph! graph)
  (let [nodes (:nodes graph)
        edges (:edges graph)
        by-id (into {} (map (juxt :id identity)) nodes)
        ins (group-by :target edges)
        output (first (filter #(= "output" (:type %)) nodes))
        ctes (volatile! [])
        seen (volatile! {})
        visiting (volatile! #{})]
    (letfn [(emit! [node inputs]
              (if-let [nm (get @seen (:id node))]
                nm
                (let [nm (str "n" (inc (count @ctes)))]
                  (let [decision (when (= step-id (:id node)) (decision-condition node))]
                    (vswap! ctes conj [nm (if decision
                                           (str "SELECT CASE WHEN " decision " THEN '保留' ELSE '剔除' END AS rule_decision, * FROM " (:in inputs))
                                           (node-sql node inputs))]))
                  (vswap! seen assoc (:id node) nm)
                  nm)))
            (visit [node]
              (let [id (:id node)]
                (when (contains? @visiting id)
                  (graph-error! "编排图中存在环路"))
                (if-let [nm (get @seen id)]
                  nm
                  (do
                    (vswap! visiting conj id)
                    (let [nm (case (:type node)
                               ("source" "logical_view") (emit! node {})
                               "join" (let [es (vec (get ins id))
                                            [l r] (sort-by #(case (:target_handle %) "left" 0 "right" 2 1) es)
                                            ln (visit (by-id (:source l)))
                                            rn (visit (by-id (:source r)))]
                                        (emit! node {:left ln :right rn}))
                               (let [in (first (get ins id))]
                                 (emit! node {:in (visit (by-id (:source in)))})))]
                      (vswap! visiting disj id)
                      nm)))))]
      (let [target (if step-id (or (by-id step-id) (fail 404 "lineage.step_missing" "规则节点不存在")) output)
            last-name (visit target)
            sql (str "WITH " (str/join ",\n     " (map (fn [[nm s]] (str nm " AS (" s ")")) @ctes))
                     "\nSELECT * FROM " last-name)
            params (declared-params output)
            declared (set (map :name params))
            used (sql-params sql)]
        (when-let [missing (seq (remove declared used))]
          (fail 422 "pipeline.param" (str "SQL 参数 " (str/join ", " (sort missing)) " 未在输出节点声明")))
        (when-let [unused (when-not step-id (seq (remove used declared)))]
          (fail 422 "pipeline.param" (str "输出节点声明的参数 " (str/join ", " (sort unused)) " 未在编排中使用")))
        {:sql sql
         :sources (vec (sort (distinct
                              (remove str/blank?
                                      (mapcat (fn [n]
                                                (case (:type n)
                                                  "source" [(text (get-in n [:config :datasource]))]
                                                  "logical_view" (get-in n [:config :sources])
                                                  [])) nodes)))))
         :params (filterv #(used (:name %)) params)})))))

;; ---------------------------------------------------------------- 权限 / 执行
(defn- allowed-sources [query-fn user]
  (let [grants (:datasource-grants (ask/load-policies query-fn tenant-id))]
    (set (mapcat #(get grants %) (:roles user)))))

(defn- check-sources! [query-fn user sources]
  (let [known (into {} (map (juxt :code identity)) (query-fn :list-datasource-cards {:tenant_id tenant-id}))
        allowed (allowed-sources query-fn user)]
    (doseq [code sources]
      (let [d (get known code)]
        (when-not d (fail 422 "pipeline.source_unknown" (str "数据源不存在: " code)))
        (when (= "disabled" (:status d)) (fail 422 "pipeline.source_disabled" (str "数据源已停用: " code)))
        (when-not (contains? allowed code)
          (fail 403 "pipeline.source_forbidden" (str "没有数据源 " code " 的访问权限")))))
    (vec (distinct sources))))

(defn- compile-and-validate
  ([deps user graph] (compile-and-validate deps user graph nil))
  ([{:keys [ai query-fn]} user graph step-id]
  (let [{:keys [sql sources params]} (compile-graph graph step-id)]
    (when (empty? sources)
      (fail 422 "pipeline.sources" "编排中没有可用的数据源节点"))
    (let [sources (check-sources! query-fn user sources)
          out (ai/federation-validate! ai {:sql sql :sources sources})
          checked (vec (keep :code (:sources out)))]
      {:sql sql
       :sources (if (seq checked) checked sources)
       :input-refs (vec (for [src (:sources out) t (:tables src)]
                          {:datasource (:code src) :schema_name (:schema t) :table (:table t)}))
       :params params}))))

(defn- coerce-value [type v]
  (cond
    (nil? v) nil
    (= type "integer") (try
                         (let [n (bigdec (str v))]
                           (.longValueExact ^java.math.BigDecimal n))
                         (catch Exception _ (fail 422 "pipeline.param" (str "参数应为整数: " v))))
    (= type "number") (try
                        (let [n (Double/parseDouble (str v))]
                          (if (Double/isFinite n) n (throw (NumberFormatException.))))
                        (catch Exception _ (fail 422 "pipeline.param" (str "参数应为数字: " v))))
    (= type "boolean") (case (str/lower-case (str v))
                         ("true" "1") true
                         ("false" "0") false
                         (fail 422 "pipeline.param" (str "参数应为布尔值: " v)))
    :else (str v)))

(defn- typed-params [declared provided]
  (let [provided (into {} (map (fn [[k v]] [(keyword (name k)) v]) (or provided {})))]
    (into {}
          (keep (fn [{:keys [name type default required]}]
                  (let [k (keyword name)
                        present? (contains? provided k)
                        v (if present? (get provided k) default)]
                    (when (and required (nil? v))
                      (fail 422 "pipeline.param_missing" (str "缺少参数: " name)))
                    (when (some? v) [k (coerce-value type v)]))))
          declared)))

(defn- execute! [{:keys [ai] :as deps} user compiled params limit timeout]
  (ai/federation-query! ai {:sql (:sql compiled)
                            :sources (:sources compiled)
                            :params (typed-params (:params compiled) params)
                            :limit (clamp limit 1 max-rows-limit 200)
                            :timeout_ms (clamp timeout 1000 120000 30000)
                            :policies (federation/policy-rules deps user (:sources compiled))}))

;; ---------------------------------------------------------------- 管线 CRUD
(defn- pipeline-view [row]
  (-> row
      (update :sources split-csv)
      (update :description #(or % ""))
      (update :status #(or % "draft"))))

(defn- detail-view [row]
  (let [v (pipeline-view row)]
    (-> v
        (assoc :graph (normalize-graph (:graph v)))
        (dissoc :graph-frozen))))

(defn- row! [query-fn id]
  (or (query-fn :get-data-pipeline {:tenant_id tenant-id :id id})
      (fail 404 "pipeline.not_found" "编排不存在")))

(defn- ensure-visible! [query-fn user row]
  (let [allowed (allowed-sources query-fn user)
        missing (remove allowed (:sources (pipeline-view row)))]
    (when (seq missing)
      (fail 403 "pipeline.forbidden" (str "没有数据源访问权限: " (str/join "、" missing)))))
  row)

(defn list-all [{:keys [query-fn] :as deps} user]
  (let [allowed (allowed-sources query-fn user)]
    (->> (query-fn :list-data-pipelines {:tenant_id tenant-id})
         (map pipeline-view)
         (filter #(every? allowed (:sources %)))
         vec)))

(defn get-one [{:keys [query-fn] :as deps} user id]
  (let [row (row! query-fn id)]
    (ensure-visible! query-fn user row)
    (detail-view row)))

(defn- read-graph! [graph]
  (let [g (normalize-graph graph)]
    (validate-graph! g)
    g))

(defn create! [{:keys [query-fn] :as deps} user {:keys [code name description graph status]}]
  (let [code (text code)
        name (text name)]
    (when-not (and code (re-matches code-re code))
      (fail 422 "pipeline.code" "编码须为小写字母开头的 2–31 位字母、数字或下划线"))
    (when-not name (fail 422 "pipeline.name" "请填写编排名称"))
    (when-not (contains? pipeline-statuses (or status "draft"))
      (fail 422 "pipeline.status" "状态只能是 draft / active / disabled"))
    (when (query-fn :get-data-pipeline-by-code {:tenant_id tenant-id :code code})
      (fail 409 "pipeline.conflict" (str "编排编码已存在: " code)))
    (let [graph (read-graph! graph)
          compiled (compile-and-validate deps user graph)
          {:keys [id]} (query-fn :insert-data-pipeline!
                                 {:tenant_id tenant-id :code code :name name
                                  :description (or (text description) "")
                                  :graph (->json graph) :sources (pg-array (:sources compiled))
                                  :input_refs (->json (:input-refs compiled)) :status (or status "draft") :user_id (:id user)})]
      (audit! query-fn user "pipeline.create" id {:code code :sources (:sources compiled)})
      (get-one deps user id))))

(defn update! [{:keys [query-fn] :as deps} user id {:keys [code name description graph status]}]
  (let [row (row! query-fn id)
        _ (ensure-visible! query-fn user row)
        code (or (text code) (:code row))]
    (when-not (= code (:code row))
      (fail 422 "pipeline.code_immutable" "编排编码不可修改"))
    (let [graph (read-graph! (or graph (:graph (detail-view row))))
          compiled (compile-and-validate deps user graph)
          status (or status (:status row))]
      (when-not (contains? pipeline-statuses status)
        (fail 422 "pipeline.status" "状态只能是 draft / active / disabled"))
      (query-fn :update-data-pipeline!
                {:tenant_id tenant-id :id id :code code
                 :name (or (text name) (:name row))
                 :description (if (nil? description) (:description row) (or (text description) ""))
                 :graph (->json graph) :sources (pg-array (:sources compiled))
                 :input_refs (->json (:input-refs compiled)) :status status :user_id (:id user)})
      (audit! query-fn user "pipeline.update" id {:code code :sources (:sources compiled)})
      (get-one deps user id))))

(defn delete! [{:keys [query-fn] :as deps} user id]
  (let [p (get-one deps user id)]
    (query-fn :delete-data-pipeline! {:tenant_id tenant-id :id id})
    (audit! query-fn user "pipeline.delete" id {:code (:code p)})
    {:id id :code (:code p)}))

;; ---------------------------------------------------------------- 预览 / 运行
(defn preview
  "试算未保存的画布: 编译 + 校验 + 联邦执行 (最多 100 行)。"
  [{:keys [query-fn] :as deps} user {:keys [graph params limit]}]
  (let [compiled (compile-and-validate deps user (read-graph! graph))
        out (execute! deps user compiled params (clamp limit 1 1000 100) 30000)]
    (audit! query-fn user "pipeline.preview" nil
            {:sources (:sources compiled) :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)})
    (assoc out :sql (:sql compiled) :sql_params (:params compiled) :sources (:sources compiled))))

(defn run-saved
  "读取当前已保存的修订并执行，返回实际使用的修订号。"
  [{:keys [query-fn] :as deps} user id {:keys [params limit]}]
  (let [p (get-one deps user id)
        compiled (compile-and-validate deps user (:graph p))
        out (execute! deps user compiled params (clamp limit 1 max-rows-limit 200) 30000)]
    (audit! query-fn user "pipeline.run" id
            {:code (:code p) :revision (:revision p) :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)})
    (assoc out :pipeline_id id :revision (:revision p) :sql (:sql compiled) :sources (:sources compiled))))

;; ---------------------------------------------------------------- 定时编排
(defn- schedule-view [row]
  (when row (update row :params #(or (<-json %) {}))))

(defn get-schedule [{:keys [query-fn] :as deps} user pipeline-id]
  (get-one deps user pipeline-id)
  (schedule-view (query-fn :get-pipeline-schedule {:tenant_id tenant-id :pipeline_id pipeline-id})))

(defn save-schedule! [{:keys [query-fn] :as deps} user pipeline-id
                      {:keys [interval_minutes params enabled]}]
  (get-one deps user pipeline-id)
  (let [minutes (long (or interval_minutes 60))]
    (when-not (<= 5 minutes 10080)
      (fail 422 "pipeline.schedule_interval" "调度间隔必须是 5–10080 分钟"))
    (when-not (or (nil? params) (map? params))
      (fail 422 "pipeline.schedule_params" "调度参数必须是对象"))
    (query-fn :upsert-pipeline-schedule!
              {:tenant_id tenant-id :pipeline_id pipeline-id :interval_minutes minutes
               :params (->json (or params {})) :enabled (not= false enabled) :user_id (:id user)})
    (audit! query-fn user "pipeline.schedule" pipeline-id
            {:interval_minutes minutes :enabled (not= false enabled)})
    (get-schedule deps user pipeline-id)))

(defn delete-schedule! [{:keys [query-fn] :as deps} user pipeline-id]
  (get-one deps user pipeline-id)
  (query-fn :delete-pipeline-schedule! {:tenant_id tenant-id :pipeline_id pipeline-id})
  (audit! query-fn user "pipeline.schedule_delete" pipeline-id {})
  {:pipeline_id pipeline-id :deleted true})

(defn run-due-schedules!
  "认领到期任务并顺序执行。认领条件防止多实例重复；每次运行仍重新校验权限、策略与数据源。"
  [{:keys [query-fn] :as deps}]
  (doseq [candidate (query-fn :list-due-pipeline-schedules {})]
    (when-let [job (query-fn :claim-pipeline-schedule! {:id (:id candidate)})]
      (try
        (let [user (ask/load-user query-fn (:created_by job))]
          (when-not user (fail 403 "pipeline.schedule_owner_missing" "调度创建人已不存在"))
          (let [out (run-saved deps user (:pipeline_id job)
                               {:params (or (<-json (:params job)) {}) :limit max-rows-limit})]
            (query-fn :finish-pipeline-schedule!
                      {:id (:id job) :status "succeeded" :error nil
                       :row_count (long (or (:row_count out) 0))})))
        (catch Throwable e
          (log/error e "编排调度失败" (:pipeline_id job))
          (query-fn :finish-pipeline-schedule!
                    {:id (:id job) :status "failed" :error (subs (str (ex-message e)) 0 (min 1000 (count (str (ex-message e)))))
                     :row_count nil}))))))

(defmethod ig/init-key :askdata/pipeline-scheduler [_ {:keys [interval-seconds] :as deps}]
  (let [seconds (max 10 (try (Long/parseLong (str (or interval-seconds 60)))
                             (catch Exception _ 60)))
        ex (java.util.concurrent.Executors/newSingleThreadScheduledExecutor)]
    (.scheduleAtFixedRate ex ^Runnable #(try (run-due-schedules! deps)
                                              (catch Throwable e (log/error e "编排调度器轮询失败")))
                          10 seconds java.util.concurrent.TimeUnit/SECONDS)
    ex))

(defmethod ig/halt-key! :askdata/pipeline-scheduler [_ ex]
  (when ex (.shutdownNow ^java.util.concurrent.ExecutorService ex)))

;; ---------------------------------------------------------------- 发布 / 令牌
(defn- api-view [row]
  (-> row
      (update :sources split-csv)
      (update :description #(or % ""))
      (update :params <-json)
      (update :token_prefix #(or % ""))
      (update :call_count #(or % 0))))

(defn- published-apis [query-fn]
  (->> (query-fn :list-data-apis {:tenant_id tenant-id})
       (map api-view)
       (filter #(= "published" (:status %)))
       vec))

(defn list-apis [{:keys [query-fn] :as deps} user]
  (let [allowed (allowed-sources query-fn user)]
    (->> (query-fn :list-data-apis {:tenant_id tenant-id})
         (map api-view)
         (filter #(every? allowed (:sources %)))
         vec)))

(defn asset-catalog
  "按当前角色的数据源授权形成目录。对外只返回展示字段。"
  [{:keys [query-fn] :as deps} user]
  (let [allowed (allowed-sources query-fn user)
        params {:tenant_id tenant-id}
        item (fn [kind id label identifier source description]
               {:key (str kind "/" id) :category kind :name label :identifier identifier
                :source source :description description})
        sources (for [d (query-fn :list-datasource-cards params) :when (allowed (:code d))]
                  (item "数据源" (:id d) (:name d) (:code d) (:type d) (:status d)))
        tables (for [t (query-fn :list-schema-table-index params) :when (allowed (:datasource t))]
                 (assoc (item "物理表" (:id t) (:table_name t) (str (:schema_name t) "." (:table_name t))
                              (:datasource t) (:comment t)) :lineage_id (lineage/table-key t)))
        datasets (when (contains? (:permissions user) "model.edit")
                   (for [d (query-fn :list-objects (assoc params :kind "dataset" :q nil))
                         :let [definition (ws/->data (:definition d)) src (:datasource definition)]
                         :when (and (allowed src) (not= "deprecated" (:status d)))]
                     (item "数据集" (:id d) (:label d) (:ref d) src (get-in definition [:source :table]))))
        views (for [v (federation/list-all deps user)]
                (assoc (item "逻辑视图" (:id v) (:name v) (:code v) (str/join ", " (:sources v)) (:description v))
                       :steward (:updated_by_name v) :edition (str "r" (:revision v))))
        docs (when (contains? (:permissions user) "model.edit")
               (for [[id rows] (group-by :id (query-fn :list-parse-documents (assoc params :owner_id (:id user))))
                     :let [doc (first rows)
                           targets (for [r rows :when (allowed (:datasource r))]
                                     (str (:datasource r) " / " (:schema_name r) "." (:table_name r)
                                          "（" (:inserted_rows r) " 行 · " (:parse_mode r) "）"))]]
                 (assoc (item "原始文档" id (:file_name doc) (str "DOC-" id) "我的上传"
                              (str/join "；" targets))
                        :steward (:owner doc) :edition (when-let [sha (:checksum doc)] (str "SHA " (subs sha 0 (min 8 (count sha)))))
                        :document_id id :checksum (:checksum doc) :has_excerpt (:has_excerpt doc))))
        pipelines (for [p (list-all deps user)]
                    (assoc (item "治理编排" (:id p) (:name p) (:code p) (str/join ", " (:sources p)) (:description p))
                           :steward (:updated_by_name p) :edition (str "r" (:revision p))))
        apis (for [a (list-apis deps user) :when (= "published" (:status a))]
               (assoc (item "已发布 API" (:id a) (:name a) (str "/api/open/v1/" (:slug a))
                            (str/join ", " (:sources a)) (str (:method a) " " (:description a)))
                      :steward (:published_by_name a) :edition (str "v" (:version a))))]
    (vec (concat sources tables datasets views apis docs pipelines))))

(defn lineage-detail [{:keys [query-fn] :as deps} user kind id]
  (let [allowed (allowed-sources query-fn user)
        params {:tenant_id tenant-id :allowed (pg-array allowed)}
        graphs (fn [q] (map #(-> % (update :graph normalize-graph) (update :refs <-json)) (query-fn q params)))]
    (let [detail (lineage/detail {:tables (filter #(allowed (:datasource %)) (query-fn :list-schema-table-index params))
                     :documents (when (contains? (:permissions user) "model.edit")
                                  (query-fn :list-parse-documents (assoc params :owner_id (:id user))))
                     :pipelines (graphs :list-lineage-pipelines)
                     :releases (graphs :list-lineage-releases)
                     :apis (filter #(= "published" (:status %)) (list-apis deps user))
                     :views (federation/list-all deps user)}
                    kind id)]
      (cond-> detail
        (and (#{"api" "release"} kind) (contains? (:permissions user) "audit.read"))
        (assoc :calls (query-fn :list-lineage-calls (assoc params :kind kind :id id)))))))

(defn lineage-records [{:keys [query-fn] :as deps} user kind id {:keys [revision step params]}]
  (let [row (case kind
              "pipeline" (let [r (row! query-fn id)]
                           (when (every? (allowed-sources query-fn user) (split-csv (:sources r))) r))
              "release" (query-fn :get-lineage-release {:id id :tenant_id tenant-id
                                                        :allowed (pg-array (allowed-sources query-fn user))})
              nil)
        _ (when-not row (fail 404 "lineage.not_found" "资产不存在或不可见"))
        _ (when-not (= revision (or (:version row) (:revision row)))
            (fail 409 "lineage.changed" "编排已更新，请重新打开追溯"))
        graph (normalize-graph (:graph row))
        n (some #(when (= step (:id %)) %) (:nodes graph))
        compiled (if (and (= kind "release") (= "output" (:type n)))
                   {:sql (:sql_text row) :sources (split-csv (:sources row))
                    :params (declared-params n)}
                   (compile-and-validate deps user graph step))
        result (execute! deps user compiled params 100 30000)]
    (audit! query-fn user "lineage.replay" id {:kind kind :revision revision :step step :rows (:row_count result)})
    (assoc (select-keys result [:columns :rows :row_count :warnings :truncated :elapsed_ms])
           :decision (boolean (decision-condition n)) :checked_at (str (java.time.Instant/now)))))

(defn get-api [{:keys [query-fn] :as deps} user id]
  (let [row (or (query-fn :get-data-api {:tenant_id tenant-id :id id})
                (fail 404 "api.not_found" "数据 API 不存在"))]
    (ensure-visible! query-fn user {:sources (:sources (api-view row))})
    (api-view row)))

(defn publish! [{:keys [query-fn] :as deps} user id {:keys [slug name description max_rows timeout_ms method]}]
  (let [p (get-one deps user id)
        compiled (compile-and-validate deps user (:graph p))
        _ (when (some #(contains? #{"offset" "sort_by" "sort_order"} (:name %)) (:params compiled))
            (fail 422 "api.reserved_param" "offset、sort_by 和 sort_order 是分页保留参数，请为业务参数另取名称"))
        _ (when (empty? (:sources compiled))
            (fail 422 "pipeline.sources" "编排中没有可用的数据源节点"))
        slug (or (text slug) (:code p))
        method (str/lower-case (or (text method) "both"))]
    (when-not (contains? #{"get" "post" "both"} method)
      (fail 422 "api.method" "请求方法只能是 GET、POST 或两者"))
    (when-not (re-matches slug-re slug)
      (fail 422 "api.slug" "API 路径须为小写字母开头的 2–49 位字母、数字、下划线或短横线"))
    (when (contains? reserved-slugs slug)
      (fail 422 "api.slug_reserved" (str "API 路径 " slug " 为系统保留字")))
    (let [existing (query-fn :get-data-api-by-pipeline {:tenant_id tenant-id :pipeline_id id})
          token (when-not existing (new-token))
          token-hash (if token (token-hash token) (:token_hash existing))
          token-prefix (if token (token-prefix token) (:token_prefix existing))
          name (or (text name) (:name p))
          api-id (try
                   (:id (query-fn :upsert-data-api!
                                  {:tenant_id tenant-id :pipeline_id id :slug slug :name name
                                   :description (or (text description) (:description p) "")
                                   :graph (->json (:graph p)) :sql_text (:sql compiled)
                                   :pipeline_revision (:revision p) :input_refs (->json (:input-refs compiled))
                                   :sources (pg-array (:sources compiled))
                                   :params (->json (:params compiled))
                                   :max_rows (clamp max_rows 1 max-rows-limit 1000)
                                   :timeout_ms (clamp timeout_ms 1000 120000 30000) :method method
                                   :token_hash token-hash :token_prefix token-prefix
                                   :user_id (:id user)}))
                   (catch org.postgresql.util.PSQLException e
                     (if (= "23505" (.getSQLState e))
                       (fail 409 "api.conflict" (str "API 路径已被占用: " slug))
                       (throw e))))
          api (api-view (query-fn :get-data-api {:tenant_id tenant-id :id api-id}))]
      (audit! query-fn user "pipeline.publish" id
              {:code (:code p) :slug slug :version (:version api)})
      (cond-> api
        token (assoc :token token)))))

(defn rotate-token! [{:keys [query-fn] :as deps} user id]
  (let [api (get-api deps user id)
        token (new-token)]
    (query-fn :update-data-api-token! {:tenant_id tenant-id :id id
                                      :token_hash (token-hash token) :token_prefix (token-prefix token)})
    (audit! query-fn user "pipeline.token_rotate" (:pipeline_id api) {:slug (:slug api)})
    {:api (assoc api :token_prefix (token-prefix token)) :token token}))

(defn set-api-status! [{:keys [query-fn] :as deps} user id status]
  (let [api (get-api deps user id)]
    (when-not (contains? api-statuses status)
      (fail 422 "api.status" "API 状态只能是 published / disabled"))
    (query-fn :set-data-api-status! {:tenant_id tenant-id :id id :status status})
    (audit! query-fn user "pipeline.api_status" (:pipeline_id api) {:slug (:slug api) :status status})
    (assoc api :status status)))

;; ---------------------------------------------------------------- 对外调用
(defn- rows->csv [columns rows]
  (let [cell (fn [v]
               (let [s (cond
                         (nil? v) ""
                         (double? v) (str (bigdec v))
                         :else (str v))]
                 (if (re-find #"[\",\n\r]" s)
                   (str "\"" (str/replace s "\"" "\"\"") "\"")
                   s)))]
    (str "\uFEFF"
         (str/join "\n" (cons (str/join "," (map #(cell (or (:name %) %)) columns))
                              (map #(str/join "," (map cell %)) rows)))
         "\n")))

(defn call-published!
  "按发布快照执行; 返回查询结果 (format=csv 时附带 :csv)。"
  ([deps opts] (call-published! deps opts nil))
  ([{:keys [query-fn ai] :as deps} {:keys [slug token params limit format offset sort_by sort_order method]} caller]
  (let [row (query-fn :get-data-api-by-slug {:tenant_id tenant-id :slug slug})]
    (when (and caller (or (nil? row) (not (every? (allowed-sources query-fn caller) (split-csv (:sources row))))))
      (fail 404 "api.not_found" "接口不存在或不可见"))
    (when-not row
      (fail 401 "api.not_found" "API 不存在或令牌无效"))
    (when-not (= "published" (:status row))
      (fail 403 "api.disabled" "API 已停用"))
    (when-not (or caller (token-valid? token (:token_hash row)))
      (fail 401 "api.unauthorized" "令牌无效"))
    (when-not (or (= "both" (:method row)) (= (or method "get") (:method row)))
      (fail 405 "api.method_not_allowed" "该 API 不支持此请求方法"))
    (let [declared (<-json (:params row))
          _ (when (some #(contains? #{"offset" "sort_by" "sort_order"} (:name %)) declared)
              (fail 422 "api.reserved_param" "已发布的业务参数与分页参数冲突，请重命名后重新发布"))
          p (typed-params declared params)
          lim (clamp limit 1 (:max_rows row) (:max_rows row))
          sources (split-csv (:sources row))
          publisher (ask/load-user query-fn (:published_by row))
          _ (when-not publisher (fail 403 "api.publisher_missing" "API 发布者已不存在，已拒绝执行"))
          _ (check-sources! query-fn publisher sources)
          policies (distinct (concat (federation/policy-rules deps publisher sources)
                                     (when caller (federation/policy-rules deps caller sources))))
          out (ai/federation-query! ai {:sql (:sql_text row)
                                        :sources sources
                                        :params p :limit lim :timeout_ms (:timeout_ms row)
                                        :offset (or offset 0) :sort_by sort_by :sort_order (or sort_order "asc")
                                        :policies (vec policies)})]
      (query-fn :touch-data-api! {:id (:id row)})
      (query-fn :audit! {:tenant_id tenant-id :actor_id (or (:id caller) (:published_by row)) :action "data_api.call"
                         :object_type "data_api" :object_id (str (:id row))
                         :detail (->json {:slug slug :version (:version row) :row_count (:row_count out)
                                          :auth_mode (if caller "account" "token") :method (or method "get")
                                          :elapsed_ms (:elapsed_ms out)}) :trace_id nil})
      (cond-> (assoc out :api {:slug (:slug row) :name (:name row) :version (:version row)
                               :published_at (:published_at row)})
        (= "csv" (some-> format str/lower-case)) (assoc :csv (rows->csv (:columns out) (:rows out))))))))

;; ---------------------------------------------------------------- 在线文档
(defn- esc [x]
  (str/escape (str (or x "")) {\& "&amp;" \< "&lt;" \> "&gt;" \" "&quot;" \' "&#39;"}))

(defn- param-type-label [t]
  (case t "integer" "整数" "number" "数字" "boolean" "布尔" "string" "字符串" (or t "字符串")))

(defn- param-table [ps]
  (when (seq ps)
    (str "<table class=\"pt\"><thead><tr><th>参数</th><th>类型</th><th>必填</th><th>默认值</th><th>说明</th></tr></thead><tbody>"
         (apply str
                (for [p ps]
                  (str "<tr><td><code>" (esc (:name p)) "</code></td><td>" (esc (param-type-label (:type p)))
                       "</td><td>" (if (:required p) "是" "否") "</td><td>"
                       (esc (if (nil? (:default p)) "—" (:default p)))
                       "</td><td>" (esc (:description p)) "</td></tr>")))
         "</tbody></table>")))

(defn- try-form [api]
  (let [ps (:params api)]
    (str "<div class=\"try\" data-slug=\"" (esc (:slug api)) "\" data-method=\"" (esc (:method api)) "\">"
         "<div class=\"try-title\">在线调试</div>"
         (when (= "both" (:method api))
           "<label>请求方法 <select class=\"try-method\"><option>GET</option><option selected>POST</option></select></label>")
         (apply str
                (for [p ps]
                  (str "<label>" (esc (:name p)) " <span class=\"muted\">" (esc (param-type-label (:type p)))
                       (when (:required p) " · 必填") "</span>"
                       "<input class=\"try-param\" data-name=\"" (esc (:name p)) "\" value=\""
                       (esc (if (nil? (:default p)) "" (:default p))) "\" placeholder=\""
                       (esc (:description p)) "\"></label>")))
         "<button type=\"button\" class=\"try-run\">调用 API</button>"
         "<div class=\"try-result\" aria-live=\"polite\"></div><details><summary>响应 JSON</summary><pre class=\"try-out\">等待调用…</pre></details></div>")))

(defn- api-card [api]
  (let [url (str "/api/open/v1/" (:slug api))
        params (:params api)
        qs (str/join "&" (map (fn [p] (str (:name p) "=…")) (remove #(nil? (:default %)) params)))
        curl (str "curl " (when (= "post" (:method api)) "-X POST ") "-H \"Authorization: Bearer $DATA_API_TOKEN\" \\\n  \""
                  url (when (seq qs) (str "?" qs)) "\"")]
    (str "<section class=\"api\" id=\"api-" (esc (:slug api)) "\">"
         "<div class=\"api-head\"><div><h2>" (esc (:name api)) "</h2>"
         "<div class=\"slug\"><span class=\"method\">" (esc (str/upper-case (:method api))) "</span><code>" (esc url) "</code></div></div>"
         "<div class=\"meta\">v" (esc (:version api)) " · 版本 " (esc (:version api))
         " · 最多 " (esc (:max_rows api)) " 行</div></div>"
         (when (seq (str (:description api)))
           (str "<p class=\"desc\">" (esc (:description api)) "</p>"))
         "<div class=\"auth\"><b>认证</b> <code>Authorization: Bearer &lt;令牌&gt;</code> "
         "（在「编排与 API」页面发布后获取；POST 请求体为 JSON，也可继续用查询参数）</div>"
         "<p>分页与排序：limit、offset、sort_by、sort_order（asc/desc）；非首页须指定稳定排序字段。</p>"
         (or (param-table params) "<p class=\"muted\">无业务参数。</p>")
         "<pre class=\"curl\">" (esc curl) "</pre>"
         (try-form api)
         "</section>")))

(def ^:private docs-css
  (str "body{margin:0;font:14px/1.65 -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',sans-serif;color:#1f2329;background:#f5f6f8}"
       "header{background:#0f1b3d;color:#fff;padding:34px 48px}header h1{margin:0 0 6px;font-size:26px}"
       "header p{margin:0;color:#b9c3dc}.wrap{max-width:980px;margin:0 auto;padding:24px 48px 64px}"
       ".toolbar{display:flex;gap:16px;align-items:center;margin:18px 0;color:#646a73}"
       ".toolbar input{flex:1;padding:8px 10px;border:1px solid #d0d5dd;border-radius:6px}"
       ".toolbar a{color:#1f4fd8;text-decoration:none}"
       ".api{background:#fff;border:1px solid #e5e6eb;border-radius:10px;padding:22px 24px;margin:18px 0}"
       ".api-head{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}"
       ".api h2{margin:0 0 8px;font-size:19px}.meta{color:#8a94a6;font-size:12px;white-space:nowrap}"
       ".slug{display:flex;align-items:center;gap:8px}.method{background:#e8f0ff;color:#1f4fd8;font-weight:600;border-radius:4px;padding:1px 7px;font-size:12px}"
       ".slug code{color:#1f2329}.desc{color:#4e5969}.auth{background:#f7f8fa;border-radius:6px;padding:9px 12px;color:#4e5969;font-size:13px;margin:12px 0}"
       ".pt{border-collapse:collapse;width:100%;margin:12px 0;font-size:13px}.pt th,.pt td{border:1px solid #e5e6eb;padding:7px 10px;text-align:left}"
       ".pt th{background:#f7f8fa;color:#4e5969;font-weight:500}.curl{background:#0f1b3d;color:#d7e0f7;border-radius:8px;padding:14px 16px;overflow:auto;font-size:12.5px}"
       ".try{margin-top:16px;border-top:1px dashed #d9dde3;padding-top:14px}.try-title{font-weight:600;margin-bottom:8px}"
       ".try label{display:block;margin:8px 0;color:#4e5969}.try input{padding:7px 9px;border:1px solid #d0d5dd;border-radius:6px;margin-left:8px;min-width:220px}"
       ".try-run{margin-top:8px;background:#1f4fd8;color:#fff;border:0;border-radius:6px;padding:8px 18px;cursor:pointer}"
       ".try-out{background:#f7f8fa;border:1px solid #e5e6eb;border-radius:6px;padding:12px;min-height:40px;overflow:auto;font-size:12.5px}"
       ".muted{color:#8a94a6}.empty{background:#fff;border:1px dashed #d0d5dd;border-radius:10px;padding:24px;color:#8a94a6}"))

(def ^:private docs-js
  (str "(function(){"
       "var token=document.getElementById('token');"
       "var saved=token&&localStorage.getItem('askdata_api_token');if(saved&&token)token.value=saved;"
       "if(token)token.addEventListener('change',function(){localStorage.setItem('askdata_api_token',token.value)});"
       "function showResult(box,r){var dst=box.querySelector('.try-result');dst.replaceChildren();"
       "var label=document.createElement('p');dst.appendChild(label);var data=r.body;"
       "label.textContent='HTTP '+r.status+(r.ok?' · 返回 '+data.row_count+' 行 · v'+data.api.version:' · '+(data.error&&data.error.message||'请求失败'));"
       "if(!r.ok||!Array.isArray(data.rows))return;var table=document.createElement('table');table.className='pt';dst.appendChild(table);"
       "function line(tr,tag,values){values.forEach(function(v){var cell=document.createElement(tag);cell.textContent=v===null?'NULL':String(v);tr.appendChild(cell)})}"
       "line(table.createTHead().insertRow(),'th',data.columns.map(function(c){return c.name||c}));"
       "var body=table.createTBody();data.rows.slice(0,100).forEach(function(row){line(body.insertRow(),'td',row)});"
       "if(data.rows.length>100)label.textContent+=' · 表格显示前 100 行'}"
       "function render(v){return typeof v==='string'?v:JSON.stringify(v,null,2)}"
       "document.querySelectorAll('.curl').forEach(function(el){el.textContent=el.textContent.replace('\"/api/open/','\"'+location.origin+'/api/open/')});"
       "document.querySelectorAll('.try').forEach(function(box){"
       "box.querySelector('.try-run').addEventListener('click',function(){"
       "var slug=box.getAttribute('data-slug'),out=box.querySelector('.try-out');"
       "var params={};box.querySelectorAll('.try-param').forEach(function(i){var v=i.value.trim();if(v!=='')params[i.getAttribute('data-name')]=v});"
       "box.querySelector('.try-result').textContent='请求中…';out.textContent='请求中…';"
       "var selector=box.querySelector('.try-method'),method=selector?selector.value:(box.dataset.method==='get'?'GET':'POST');"
       "var url=token?'/api/open/v1/'+slug:'/api/v1/published/'+slug+'/call';"
       "var options={method:method,headers:{'content-type':'application/json'}};if(token)options.headers.authorization='Bearer '+token.value.trim();"
       "if(method==='GET'){var q=new URLSearchParams(params).toString();if(q)url+='?'+q}else options.body=JSON.stringify({params:params});"
       "fetch(url,options)"
       ".then(function(r){return r.text().then(function(t){return {ok:r.ok,status:r.status,body:t}})}).then(function(r){"
       "try{r.body=JSON.parse(r.body)}catch(e){};showResult(box,r);out.textContent=(r.ok?'':'HTTP '+r.status+'\\n')+render(r.body)})"
       ".catch(function(e){box.querySelector('.try-result').textContent='请求失败';out.textContent='请求失败: '+e})});});})();"))

(defn docs-html
  "自包含的数据 API 在线文档 (无需登录, 只展示已发布的 API 元数据)。"
  [{:keys [query-fn]}]
  (let [apis (published-apis query-fn)]
    (str "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
         "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
         "<title>智治引擎 · 数据 API 文档</title><style>" docs-css "</style></head><body>"
         "<header><h1>智治引擎 · 数据 API</h1>"
         "<p>由拖拽编排自动发布的只读数据接口。所有请求需携带 Bearer 令牌。</p></header>"
         "<div class=\"wrap\"><div class=\"toolbar\">"
         "<input id=\"token\" type=\"password\" placeholder=\"粘贴发布时生成的 API 令牌 (ask_…)，仅保存在本机浏览器\">"
         "<a href=\"/api/open/openapi.json\" target=\"_blank\">OpenAPI JSON</a>"
         "<span>" (count apis) " 个已发布接口</span></div>"
         (if (seq apis)
           (apply str (map api-card apis))
           "<div class=\"empty\">还没有发布的数据 API。在「编排与 API」页面完成编排后点击「发布」。</div>")
         "</div><script>" docs-js "</script></body></html>")))

(defn account-docs [{:keys [query-fn] :as deps} user slug]
  (let [api (some #(when (and (= slug (:slug %)) (= "published" (:status %))) %) (list-apis deps user))]
    (when-not api (fail 404 "api.not_found" "接口不存在或不可见"))
    (str "<!DOCTYPE html><html lang=\"zh-CN\"><meta charset=\"utf-8\"><title>业务账号调试</title><style>"
         docs-css "</style><header><h1>" (esc (:name api)) "</h1><p>业务账号 · " (esc (:display_name user))
         " · " (esc (:username user)) "</p></header><main class=\"wrap\"><a href=\"/#/assets\">返回资产目录</a>"
         "<section class=\"api\"><h2>已发布接口 v" (esc (:version api)) "</h2><code>/api/v1/published/"
         (esc slug) "/call</code><p>" (esc (:description api)) "</p>"
         (param-table (:params api)) (try-form api) "</section></main><script>" docs-js "</script></html>")))

(defn- param-schema [p]
  (let [t (case (:type p)
            "integer" "integer"
            "number" "number"
            "boolean" "boolean"
            "string")]
    ;; Older releases may have saved UI defaults as strings.
    (let [default (try (coerce-value t (:default p))
                       (catch clojure.lang.ExceptionInfo _ nil))]
      (cond-> {:type t}
        (some? default) (assoc :default default)))))

(defn- openapi-param [p]
  {:name (:name p)
   :in "query"
   :required (boolean (:required p))
   :description (or (:description p) "")
   :schema (param-schema p)})

(defn- openapi-operation [method api]
  (let [params (vec (:params api))
        props (into {} (map (fn [p] [(:name p) (param-schema p)]) params))
        base {:operationId (str method "_" (str/replace (:slug api) "-" "_"))
              :summary (:name api)
              :description (:description api)
              :tags ["data-api"]
              :security [{:bearerAuth []}]
              :responses {"200" {:description "查询结果"
                                 :content {"application/json" {:schema {:type "object"}}}}
                          "401" {:description "缺少或无效令牌"}}}]
    (if (= method "get")
      (assoc base :parameters
             (into (mapv openapi-param params)
                   [{:name "limit" :in "query" :schema {:type "integer" :minimum 1}}
                    {:name "offset" :in "query" :schema {:type "integer" :minimum 0 :maximum 100000}}
                    {:name "sort_by" :in "query" :description "结果字段；非首页必须指定稳定排序字段" :schema {:type "string"}}
                    {:name "sort_order" :in "query" :schema {:type "string" :enum ["asc" "desc"]}}]))
      (assoc base :requestBody
             {:required false
              :content {"application/json"
                        {:schema {:type "object" :properties props}}}}))))

(defn openapi
  "OpenAPI 3.1 描述 (只包含已发布 API)。"
  [{:keys [query-fn]} base-url]
  (let [apis (published-apis query-fn)]
    {:openapi "3.1.0"
     :info {:title "智治引擎 数据 API"
            :version "1.0.0"
            :description "拖拽编排发布的数据接口; 使用 Bearer 令牌访问。"}
     :servers [{:url (or base-url "")}]
     :tags [{:name "data-api" :description "已发布的数据 API"}]
     :paths (into {}
                  (map (fn [api]
                         [(str "/api/open/v1/" (:slug api))
                          (cond-> {}
                            (contains? #{"get" "both"} (:method api)) (assoc :get (openapi-operation "get" api))
                            (contains? #{"post" "both"} (:method api)) (assoc :post (openapi-operation "post" api)))]))
                  apis)
     :components {:securitySchemes {:bearerAuth {:type "http" :scheme "bearer"}}}}))
