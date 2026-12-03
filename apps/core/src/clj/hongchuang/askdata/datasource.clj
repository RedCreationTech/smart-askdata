(ns hongchuang.askdata.datasource
  "数据源管理 (05 §2.4, 06 §3.7): 登记、加密保存密码、连通/只读测试、Schema 扫描与浏览、样例数据。

  连接与扫描都由 AI Plane 执行 (它持有业务库网络与解密权限), Core 负责记录、权限、审计与结果存储。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.ai.client :as ai]
   [integrant.core :as ig]
   [hongchuang.askdata.secrets :as secrets]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)
(def Code-re #"^[a-z][a-z0-9_]{1,30}$")
(def types {"postgresql" 5432 "mysql" 3306 "dameng" 5236 "kingbase" 54321 "neo4j" 7687 "sqlite" nil})

(defn- required-fields
  "各类型必填的连接字段: Neo4j 没有数据库名, SQLite 只有一个文件路径 (存在 database 字段里)。"
  [type]
  (case type
    "neo4j" [:host :port :user]
    "sqlite" [:database]
    [:host :port :database :user]))

(defn- fail [status code message & {:as extra}]
  (throw (ex-info message (merge {:status status :code code} extra))))

(defn- ->data [s] (when (and s (not= "" s)) (json/read-value s json/keyword-keys-object-mapper)))
(defn- ->json [x] (json/write-value-as-string x))

(defn view
  "对外视图: 不含密码与密文, 只告诉是否已设置密码。"
  [row]
  (-> row
      (select-keys [:id :code :name :type :max_rows :timeout_ms :status :readonly_verified :last_checked_at :last_error
                    :has_password :table_count :introspected_at :created_at :scan_status])
      (assoc :conn (dissoc (->data (:conn row)) :password))))

(defn- audit! [query-fn user action id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "datasource"
                     :object_id (str id) :detail (->json detail) :trace_id nil}))

(defn- clean-conn
  "只保留连接必需字段; 密码单独加密存储, 不进 conn。必填项按类型取 required-fields。"
  [type {:keys [host port database user]}]
  (let [c {:host (some-> host str/trim) :port (or (some-> port str parse-long) (types type))
           :database (some-> database str/trim) :user (some-> user str/trim)}
        required (required-fields type)]
    (when-let [missing (seq (for [k required :when (or (nil? (get c k)) (= "" (get c k)))] (name k)))]
      (fail 422 "datasource.invalid" (str "连接信息缺少: " (str/join ", " missing))))
    c))

(defn- reload-ai! [ai]
  (try (ai/reload-datasources! ai)
       (catch Exception e (log/warn "通知 AI Plane 重新读取数据源失败 (30 秒内会自动刷新):" (ex-message e)))))

;; ---------------------------------------------------------------- 查询
(defn list-all [{:keys [query-fn]}]
  (mapv view (query-fn :list-datasource-cards {:tenant_id tenant-id})))

(defn- row! [query-fn id]
  (or (query-fn :get-datasource {:tenant_id tenant-id :id id})
      (fail 404 "datasource.not_found" "数据源不存在")))

(defn get-one [{:keys [query-fn] :as deps} id]
  (row! query-fn id)
  (or (some #(when (= id (:id %)) %) (list-all deps)) (fail 404 "datasource.not_found" "数据源不存在")))

;; ---------------------------------------------------------------- 登记 / 修改
(defn create!
  [{:keys [query-fn secrets ai] :as deps} user {:keys [code name type conn password max_rows timeout_ms]}]
  (let [code (some-> code str/trim)]
    (when-not (and code (re-matches Code-re code))
      (fail 422 "datasource.code" "编码须为小写字母开头的 2–31 位字母、数字或下划线, 语义模型用它引用数据源"))
    (when-not (contains? types type)
      (fail 422 "datasource.unsupported" (str "暂不支持的数据源类型: " type)))
    (when (str/blank? name) (fail 422 "datasource.invalid" "请填写名称"))
    (when (some #(= code (:code %)) (list-all deps))
      (fail 409 "datasource.conflict" (str "编码已存在: " code)))
    (let [{:keys [id]} (query-fn :insert-datasource!
                                 {:tenant_id tenant-id :code code :name (str/trim name) :type type
                                  :conn (->json (clean-conn type conn))
                                  :secret (when-not (str/blank? password)
                                            (secrets/encrypt (:key secrets) password (secrets/aad tenant-id code)))
                                  :max_rows (or max_rows 50000) :timeout_ms (or timeout_ms 30000) :created_by (:id user)})]
      ;; 建模需要: 管理员与建模师默认可访问新数据源; 业务角色需在权限管理中单独授权
      (doseq [role ["admin" "modeler"]]
        (query-fn :grant-datasource-to-role! {:tenant_id tenant-id :role role :datasource_id id}))
      (audit! query-fn user "datasource.create" id {:code code :type type})
      (reload-ai! ai)
      (get-one deps id))))

(defn update!
  "修改名称/连接/限额; 密码留空表示不修改。编码与类型不可改 (语义模型按编码引用)。"
  [{:keys [query-fn secrets ai] :as deps} user id {:keys [name conn password max_rows timeout_ms]}]
  (let [row (row! query-fn id)]
    (query-fn :update-datasource! {:tenant_id tenant-id :id id :name (or (some-> name str/trim not-empty) (:name row))
                                   :conn (->json (clean-conn (:type row) (merge (->data (:conn row)) conn)))
                                   :max_rows (or max_rows (:max_rows row)) :timeout_ms (or timeout_ms (:timeout_ms row))})
    (when-not (str/blank? password)
      (query-fn :update-datasource-secret! {:tenant_id tenant-id :id id
                                            :secret (secrets/encrypt (:key secrets) password (secrets/aad tenant-id (:code row)))}))
    (audit! query-fn user "datasource.update" id {:password_changed (not (str/blank? password))})
    (reload-ai! ai)
    (get-one deps id)))

(defn delete!
  "删除数据源。in-use: 仍在使用它的数据集 ref (工作区未废弃的 + 当前生效版本里的), 非空时拒绝。"
  [{:keys [query-fn ai]} user id in-use]
  (let [row (row! query-fn id)]
    (when (seq in-use)
      (fail 409 "datasource.in_use"
            (str "仍有 " (count in-use) " 个数据集使用该数据源 (" (str/join "、" (take 5 in-use)) (when (> (count in-use) 5) " 等")
                 "), 请先废弃这些数据集并发布")
            :refs (vec in-use)))
    (query-fn :delete-datasource! {:tenant_id tenant-id :id id})
    (audit! query-fn user "datasource.delete" id {:code (:code row)})
    (reload-ai! ai)
    {:id id :code (:code row)}))

;; ---------------------------------------------------------------- 测试 / 扫描
(defn test-config
  "保存前测试: 连接信息与密码只用于这一次测试, 不落库。"
  [{:keys [ai]} {:keys [type conn password]}]
  (when-not (contains? types type) (fail 422 "datasource.unsupported" (str "暂不支持的数据源类型: " type)))
  (ai/datasource-test! ai {:config (assoc (clean-conn type conn) :type type :password password)}))

(defn test!
  "测试已保存的数据源 (与问数时相同的配置解析路径), 结果记入状态。"
  [{:keys [query-fn ai]} user id]
  (let [row (row! query-fn id)
        r (ai/datasource-test! ai {:code (:code row)})]
    (query-fn :set-datasource-check! {:tenant_id tenant-id :id id :status (if (:ok r) "active" "error")
                                      :readonly (boolean (:readonly r)) :error (:error r)})
    (audit! query-fn user "datasource.test" id (select-keys r [:ok :readonly :error]))
    r))

(defn schema-changes
  "两次扫描的表结构差异 (纯函数)。old / new: [{:schema :table :columns [{:name :data_type :is_pk}]}]。
  old 为空 (首次扫描) 返回 nil。"
  [old new]
  (when (seq old)
    (let [idx (fn [ts] (into {} (for [t ts] [[(:schema t) (:table t)] (into {} (map (juxt :name identity)) (:columns t))])))
          a (idx old) b (idx new)
          key->m (fn [[s t]] {:schema s :table t})
          both (filter a (keys b))]
      {:tables_added (vec (sort-by (juxt :schema :table) (map key->m (remove a (keys b)))))
       :tables_removed (vec (sort-by (juxt :schema :table) (map key->m (remove b (keys a)))))
       :columns_added (vec (for [k (sort both) c (sort (keys (b k))) :when (not (get-in a [k c]))]
                             (assoc (key->m k) :column c :data_type (get-in b [k c :data_type]))))
       :columns_removed (vec (for [k (sort both) c (sort (keys (a k))) :when (not (get-in b [k c]))]
                               (assoc (key->m k) :column c :data_type (get-in a [k c :data_type]))))
       :columns_changed (vec (for [k (sort both) c (sort (keys (b k)))
                                   :let [x (get-in a [k c]) y (get-in b [k c])]
                                   :when (and x (or (not= (str/lower-case (str (:data_type x))) (str/lower-case (str (:data_type y))))
                                                    (not= (boolean (:is_pk x)) (boolean (:is_pk y)))))]
                               (assoc (key->m k) :column c :before (:data_type x) :after (:data_type y)
                                      :pk_before (boolean (:is_pk x)) :pk_after (boolean (:is_pk y)))))})))

(defn change-count [changes]
  (reduce + (map count (vals changes))))

(defn- mentions? [expr col]
  (boolean (re-find (re-pattern (str "(?i)(^|[^a-z0-9_])" (java.util.regex.Pattern/quote col) "($|[^a-z0-9_])")) (str expr))))

(defn schema-impacts
  "表结构变化影响到的语义对象 (工作区里未废弃的): 表被删的数据集; 字段被删或类型变化的维度 (expr 就是该字段);
  关联字段被删的关系; 度量表达式提到被删字段的指标。objects: [{:kind :ref :label :definition}]。"
  [code changes objects]
  (when changes
    (let [defs (into {} (map (juxt :ref identity)) objects)
          ds-table (fn [ref] (let [d (:definition (defs ref))]
                               (when (= code (:datasource d)) [(get-in d [:source :schema]) (get-in d [:source :table])])))
          gone-tables (set (map (juxt :schema :table) (:tables_removed changes)))
          gone-cols (group-by (juxt :schema :table) (:columns_removed changes))
          changed-cols (group-by (juxt :schema :table) (:columns_changed changes))
          col-in (fn [m k col] (some #(when (= col (:column %)) %) (get m k)))
          hit (fn [o reason] {:kind (:kind o) :ref (:ref o) :label (:label o) :reason reason})]
      (vec
       (for [o objects
             :let [d (:definition o)]
             r (case (:kind o)
                 "dataset" (when-let [k (ds-table (:ref o))] (when (gone-tables k) ["表已删除"]))
                 "dimension" (when-let [k (ds-table (:dataset d))]
                               (cond (gone-tables k) ["所在表已删除"]
                                     (col-in gone-cols k (:expr d)) [(str "字段 " (:expr d) " 已删除")]
                                     (col-in changed-cols k (:expr d))
                                     (let [c (col-in changed-cols k (:expr d))] [(str "字段类型变化: " (:before c) " → " (:after c))])))
                 "relationship" (let [kf (ds-table (:from d)) kt (ds-table (:to d))]
                                  (concat (when (or (gone-tables kf) (gone-tables kt)) ["关联的表已删除"])
                                          (for [[f t] (:on d)
                                                :let [c (or (when kf (col-in gone-cols kf f)) (when kt (col-in gone-cols kt t)))]
                                                :when c]
                                            (str "关联字段 " (:column c) " 已删除"))))
                 "metric" (when-let [k (some-> (get-in d [:measure :dataset]) ds-table)]
                            (cond (gone-tables k) ["度量所在表已删除"]
                                  :else (for [c (get gone-cols k) :when (mentions? (get-in d [:measure :expr]) (:column c))]
                                          (str "度量表达式用到的字段 " (:column c) " 已删除"))))
                 "entity" (concat
                            (for [dataset (:datasets d)
                                  :let [k (ds-table dataset)]
                                  :when (gone-tables k)]
                              (str "实体来源表已删除: " dataset))
                            (for [dim-ref (concat (:identity d) (:attributes d))
                                  :let [dim (:definition (defs dim-ref))
                                        k (ds-table (:dataset dim))
                                        col (:expr dim)]
                                  :when (or (col-in gone-cols k col) (col-in changed-cols k col))]
                              (str "实体属性受字段变化影响: " dim-ref)))
                 "entity_relationship" (when-let [via (:via d)]
                                           (when-let [rel (:definition (defs via))]
                                             (let [kf (ds-table (:from rel)) kt (ds-table (:to rel))]
                                               (when (or (gone-tables kf) (gone-tables kt))
                                                 ["实体关系的来源表已删除"]))))
                 "action" (when-let [metric (:metric d)]
                            (when-let [k (some-> (get-in (defs metric) [:definition :measure :dataset]) ds-table)]
                              (when (gone-tables k) ["动作依赖的指标来源表已删除"])))
                 nil)
             :when r]
         (hit o r))))))

(defn- live-objects [query-fn]
  (for [r (query-fn :list-objects {:tenant_id tenant-id :kind nil :q nil})
        :when (not= "deprecated" (:status r))]
    {:kind (:kind r) :ref (:ref r) :label (:label r) :definition (ws/->data (:definition r))}))

(defn introspect!
  "扫描 Schema 并替换该数据源已保存的表/字段 (同步执行), 同时与上次扫描对比表结构变化、找出受影响的语义对象。
  → {:summary :changes :impacts}"
  [{:keys [query-fn ai]} user id]
  (let [row (row! query-fn id)
        r (try (ai/introspect! ai {:code (:code row)})
               (catch clojure.lang.ExceptionInfo e
                 (query-fn :set-datasource-check! {:tenant_id tenant-id :id id :status "error"
                                                   :readonly (boolean (:readonly_verified row)) :error (ex-message e)})
                 (throw e)))
        old (for [[[s t] cs] (group-by (juxt :schema_name :table_name) (query-fn :schema-snapshot {:datasource_id id}))]
              {:schema s :table t :columns (for [c cs :when (:column_name c)] {:name (:column_name c) :data_type (:data_type c) :is_pk (:is_pk c)})})
        new (for [t (:tables r)] {:schema (:schema t) :table (:name t) :columns (:columns t)})
        changes (schema-changes old new)
        impacts (schema-impacts (:code row) changes (live-objects query-fn))]
    (query-fn :delete-schema! {:datasource_id id})
    (doseq [t (:tables r)
            :let [{tid :id} (query-fn :insert-schema-table! {:datasource_id id :schema_name (:schema t) :table_name (:name t)
                                                             :table_type (:type t) :comment (:comment t)
                                                             :row_estimate (:row_estimate t)})]
            c (:columns t)]
      (query-fn :insert-schema-column! {:table_id tid :column_name (:name c) :ordinal (:ordinal c) :data_type (:data_type c)
                                        :nullable (boolean (:nullable c)) :is_pk (boolean (:is_pk c)) :fk_ref (:fk_ref c)
                                        :comment (:comment c) :profile (some-> (:profile c) ->json)}))
    (query-fn :set-datasource-check! {:tenant_id tenant-id :id id :status "active"
                                      :readonly (boolean (:readonly_verified row)) :error nil})
    (let [summary {:tables (count (:tables r)) :columns (reduce + (map (comp count :columns) (:tables r)))
                   :duration_ms (:duration_ms r)
                   :profile_errors (vec (for [t (:tables r) :when (:profile_error t)] {:table (:name t) :error (:profile_error t)}))
                   :changes (when changes (change-count changes)) :impacts (count impacts)}]
      (audit! query-fn user "datasource.introspect" id summary)
      {:summary summary :changes changes :impacts impacts})))

(defn- scan-view [s]
  (when s (-> s (update :summary ->data) (update :changes ->data) (update :impacts ->data))))

(defn scans [{:keys [query-fn]} id limit]
  (row! query-fn id)
  (mapv scan-view (query-fn :list-scans {:datasource_id id :limit (or limit 10)})))

(defn scan [{:keys [query-fn]} id scan-id]
  (or (scan-view (query-fn :get-scan {:datasource_id id :id scan-id})) (fail 404 "scan.not_found" "扫描记录不存在")))

(defn start-scan!
  "后台扫描: 记一条 running 的扫描, 在后台线程里执行 introspect!, 结束时写入摘要、变化与影响。
  同一数据源已有扫描在跑 → 409。wait? 为真时同步执行完再返回 (脚本与测试用)。"
  [{:keys [query-fn] :as deps} user id wait?]
  (row! query-fn id)
  (query-fn :expire-stale-scans! {})
  (let [{sid :id} (try (query-fn :insert-scan! {:datasource_id id :started_by (:id user)})
                       (catch Exception e
                         (if (re-find #"schema_scan_running_uq" (str (ex-message e) (some-> e .getCause ex-message)))
                           (fail 409 "scan.running" "这个数据源正在扫描, 请等它完成")
                           (throw e))))
        run (fn []
              (try
                (let [{:keys [summary changes impacts]} (introspect! deps user id)]
                  (query-fn :finish-scan! {:id sid :status "succeeded" :summary (->json summary) :changes (some-> changes ->json)
                                           :impacts (->json impacts) :error nil}))
                (catch Throwable e
                  (log/warn e "扫描失败" id)
                  (query-fn :finish-scan! {:id sid :status "failed" :summary nil :changes nil :impacts nil
                                           :error (or (ex-message e) (str (type e)))}))))]
    (if wait? (run) (future (run)))
    (scan deps id sid)))

;; ---------------------------------------------------------------- 浏览
(defn tables [{:keys [query-fn]} id q]
  (row! query-fn id)
  (query-fn :list-schema-tables {:tenant_id tenant-id :datasource_id id :q (not-empty q)}))

(defn- column-view [c] (assoc c :profile (->data (:profile c))))

(defn table-detail [{:keys [query-fn]} table-id]
  (let [t (or (query-fn :get-schema-table {:tenant_id tenant-id :id table-id})
              (fail 404 "schema.table_not_found" "表不存在, 可能需要重新扫描"))]
    (assoc t :columns (mapv column-view (query-fn :list-schema-columns {:table_ids [table-id]})))))

(defn columns-of
  "多张表的字段 (生成语义草稿用)。"
  [{:keys [query-fn]} table-ids]
  (if (empty? table-ids) [] (mapv column-view (query-fn :list-schema-columns {:table_ids (vec table-ids)}))))

(defn sample
  "读取表的样例数据，使用已采集的全部主键进行稳定分页。"
  ([deps table-id limit] (sample deps table-id limit 0))
  ([{:keys [ai] :as deps} table-id limit offset]
   (let [t (table-detail deps table-id)
         order-by (mapv :column_name (filter :is_pk (:columns t)))]
     (ai/sample! ai {:code (:datasource_code t) :schema_name (:schema_name t) :table (:table_name t)
                     :limit (min 100 (max 1 (or limit 20)))
                     :offset (min 1000000 (max 0 (or offset 0))) :order_by order-by}))))

(defn profile!
  "对选定表做全量聚合统计，不再以扫描时的 200 行样本冒充数据剖析。"
  [{:keys [query-fn ai] :as deps} user table-id]
  (let [t (table-detail deps table-id)
        columns (mapv (fn [c] {:name (:column_name c) :type (:data_type c)}) (:columns t))
        out (ai/profile! ai {:code (:datasource_code t) :schema_name (:schema_name t)
                             :table (:table_name t) :columns columns :timeout_ms 180000 :top_n 5})]
    (audit! query-fn user "datasource.profile" (:datasource_id t)
            {:table_id table-id :table (:table_name t) :row_count (:row_count out)
             :column_count (:column_count out) :elapsed_ms (:elapsed_ms out)})
    out))

;; ---------------------------------------------------------------- 智能建表 (06 §4)
(defn- table-governance-closure
  "真实写入后刷新元数据并对目标关系表生成全量画像。闭环失败不能伪装主操作失败，结构化返回告警。"
  [{:keys [query-fn] :as deps} user datasource-id schema-name table-name]
  (try
    (let [{:keys [summary]} (introspect! deps user datasource-id)
          candidates (query-fn :list-schema-tables {:tenant_id tenant-id
                                                     :datasource_id datasource-id
                                                     :q table-name})
          matches (filter #(and (= table-name (:table_name %))
                                (or (str/blank? schema-name) (= schema-name (:schema_name %)))) candidates)
          table (when (= 1 (count matches)) (first matches))]
      (if table
        {:ok true :scan summary :table_id (:id table) :profile (profile! deps user (:id table))}
        {:ok false :scan summary :warning "元数据已刷新，但不能唯一定位目标表，未生成画像"}))
    (catch Exception e
      {:ok false :warning (str "主操作已成功，但自动重扫/画像失败: " (ex-message e))})))

(defn ddl-draft
  "自然语言或数据样本 → 方言无关 IR → 目标库 DDL; 不落库, 供确认与预览。"
  [{:keys [ai query-fn] :as deps} user id body]
  (let [d (get-one deps id)
        req (-> (select-keys body [:intent :sample :table :schema_name])
                (assoc :datasource (:code d)))
        out (ai/ddl-draft! ai req)]
    (audit! query-fn user "datasource.ddl_draft" id {:table (get-in out [:ir :table]) :intent (:intent body)
                                                     :source (:source (:meta out))})
    out))

(defn ddl-apply
  "执行建表 (AI Plane 侧仍有 Guard + 回读校验); 默认 dry-run, confirm=true 才真正落库。"
  [{:keys [ai query-fn] :as deps} user id body]
  (let [d (get-one deps id)
        _ (when-not (= "active" (:status d))
            (fail 409 "datasource.inactive" "数据源未启用, 不能执行建表"))
        out (ai/ddl-apply! ai {:datasource (:code d) :ir (:ir body)
                               :dry_run (if (contains? body :dry_run) (boolean (:dry_run body)) true)
                               :confirm (true? (:confirm body))})
        governance (when (and (pos? (or (:executed out) 0))
                              (true? (get-in out [:readback :ok]))
                              (not= "neo4j" (:type d)))
                     (table-governance-closure deps user id (get-in out [:readback :schema])
                                               (get-in out [:readback :table])))
        out (cond-> out governance (assoc :governance governance))]
    (audit! query-fn user "datasource.ddl_apply" id {:table (get-in body [:ir :table])
                                                     :statements (count (:statements out))
                                                     :dry_run (:dry_run out) :executed (:executed out)
                                                     :readback_ok (get-in out [:readback :ok])})
    out))

;; ---------------------------------------------------------------- 多模态解析 (06 §5, 指标 2)
(defn- parse-input
  "解析输入: 文本或附件, 加上生成/执行参数。"
  [body]
  (select-keys body [:text :file_name :content_base64 :instruction :columns :max_attempts :timeout_ms :limit]))

(defn- archive-document! [query-fn user body excerpt]
  (let [{:keys [file_name content_base64]} body]
    (when (and (str/blank? (:text body)) (seq content_base64)
               (re-find #"(?i)\.(txt|csv|json|xml|pdf|docx)$" (str file_name)))
      (when (> (count content_base64) (* 4 (quot (+ (* 20 1024 1024) 2) 3)))
        (fail 422 "parse.too_large" "文件超过 20 MB"))
      (let [raw (try (.decode (java.util.Base64/getDecoder) ^String content_base64)
                     (catch IllegalArgumentException _ (fail 422 "parse.invalid_base64" "无效文件编码")))
            sha (.digest (java.security.MessageDigest/getInstance "SHA-256") raw)]
        (query-fn :archive-parse-document!
                  {:tenant_id tenant-id :owner_id (:id user) :file_name file_name
                   :checksum (.formatHex (java.util.HexFormat/of) sha)
                   :content raw :excerpt (str/replace (str excerpt) "\u0000" "")})))))

(defn original-excerpt [{:keys [query-fn]} user id]
  (or (query-fn :get-parse-excerpt {:tenant_id tenant-id :owner_id (:id user) :id id})
      (fail 404 "parse.original_missing" "原文件不存在或没有访问权限")))

(defn original-file [{:keys [query-fn]} user id]
  (or (query-fn :get-parse-original {:tenant_id tenant-id :owner_id (:id user) :id id})
      (fail 404 "parse.original_missing" "原文件不存在或没有访问权限")))

(defn parse-detect
  "识别文件并保留原件，返回可预览的字段。"
  [{:keys [ai query-fn]} user body]
  (let [out (ai/parse-detect! ai (parse-input body))
        doc (archive-document! query-fn user body (get-in out [:source :source_excerpt]))]
    (cond-> out doc (assoc :document doc))))

(defn parse-codegen
  "大模型生成解析代码并在沙箱试跑, 返回代码、预览和尝试记录 (前端展示代码与日志)。"
  [{:keys [ai]} _user body]
  (ai/parse-codegen! ai (parse-input body)))

(defn parse-run
  "用给定 (可手改) 的代码重新解析, 不落库。"
  [{:keys [ai]} _user body]
  (ai/parse-run! ai (assoc (parse-input body) :code (:code body))))

(defn parse-export
  "基于原始输入全量重跑已确认解析器，返回 CSV/JSON；不复用页面预览行。"
  [{:keys [ai]} _user body]
  (ai/parse-export! ai (merge (parse-input body)
                              (select-keys body [:code :detected_format :output_format]))))

(defn parse-load
  "基于原始输入和已确认解析器重新做全量解析后写入；预览 rows 只为兼容旧客户端。"
  [{:keys [ai query-fn] :as deps} user id body]
  (let [d (get-one deps id)
        _ (when-not (= "active" (:status d))
            (fail 409 "datasource.inactive" "数据源未启用, 不能写入解析结果"))
        doc (archive-document! query-fn user body nil)
        out (ai/parse-load! ai (merge
                                {:datasource (:code d) :table (:table body) :schema_name (:schema_name body)
                                 :columns (some-> (:columns body) vec) :rows (some-> (:rows body) vec)
                                 :create (true? (:create body))}
                                (select-keys body [:text :file_name :content_base64 :code :detected_format :timeout_ms])))
        receipt (when doc
                  (try
                    (query-fn :record-parse-output!
                              {:document_id (:id doc) :datasource_id id :schema_name (or (:schema out) "")
                               :table_name (:table out) :parse_mode (get-in out [:parse :mode])
                               :inserted_rows (:inserted out)})
                    {:document doc}
                    (catch Exception e
                      (log/error e "写入已提交，原文件关联记录失败" (:id doc))
                      {:document doc :archive_warning "数据已写入，目录中的目标表关联记录失败，请勿重复提交"})))
        out (merge out receipt)
        governance (when (pos? (or (:inserted out) 0))
                     (table-governance-closure deps user id (:schema out) (or (:table out) (:table body))))
        out (cond-> out governance (assoc :governance governance))]
    (audit! query-fn user "datasource.parse_load" id {:table (:table body) :inserted (:inserted out)
                                                      :total_rows (:total_rows out) :create (true? (:create body))})
    out))

;; ---------------------------------------------------------------- 定时重新扫描
(defn rescan-all!
  "对所有状态可用、扫描过的数据源各发起一次后台扫描 (发起人记为系统); 正在扫描的跳过。返回发起的数据源编码。"
  [{:keys [query-fn] :as deps}]
  (vec (for [d (list-all deps)
             :when (and (= "active" (:status d)) (:introspected_at d) (not= "running" (:scan_status d)))
             :let [ok (try (start-scan! deps nil (:id d) false) true
                           (catch Exception e (log/warn "定时扫描未能发起" (:code d) (ex-message e)) false))]
             :when ok]
         (:code d))))

(defmethod ig/init-key :askdata/rescan [_ {:keys [interval-hours] :as deps}]
  (let [hours (or (some-> interval-hours str parse-double) 0)]
    (when (pos? hours)
      (log/info "定时重新扫描数据源: 每" hours "小时")
      (let [ex (java.util.concurrent.Executors/newSingleThreadScheduledExecutor)
            ms (long (* hours 3600 1000))]
        (.scheduleAtFixedRate ex ^Runnable (fn [] (try (rescan-all! deps) (catch Throwable e (log/warn e "定时扫描失败"))))
                              ms ms java.util.concurrent.TimeUnit/MILLISECONDS)
        ex))))

(defmethod ig/halt-key! :askdata/rescan [_ ex]
  (when ex (.shutdownNow ^java.util.concurrent.ExecutorService ex)))
