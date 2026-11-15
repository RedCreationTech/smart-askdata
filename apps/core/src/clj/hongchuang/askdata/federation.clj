(ns hongchuang.askdata.federation
  "跨源逻辑视图 (智治引擎 M4, 指标4)。

  视图 SQL 用 `数据源编码.表名` 或 `数据源编码.schema.表名` 引用各库的表, 由 AI Plane 的 DuckDB
  联邦引擎执行 (PostgreSQL/MySQL/金仓直连, 达梦等按需抽取)。Core 负责保存、权限与审计。

  安全边界: 视图只能引用当前用户角色已授权的数据源；查询执行前把语义层行级过滤、列脱敏/拒绝规则
  下沉到每张物理表，策略字段无法解析时 fail closed。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.federation.wizard :as wiz]
   [hongchuang.askdata.policy :as policy]
   [hongchuang.askdata.semantic.release :as rel]
   [jsonista.core :as json]))

(def tenant-id 1)
(def code-re #"^[a-z][a-z0-9_]{1,30}$")
(def statuses #{"active" "disabled"})

(defn- fail [status code message & [extra]]
  (throw (ex-info message (merge {:status status :code code} extra))))

(defn- ->json [x] (json/write-value-as-string x))

(defn- pg-array [xs]
  (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))

(defn- split-csv [s] (vec (remove str/blank? (str/split (or s "") #","))))

(defn- audit! [query-fn user action id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "logical_view"
                     :object_id (some-> id str) :detail (->json detail) :trace_id nil}))

(defn- clamp [x lo hi default]
  (let [n (try (long (or x default)) (catch Exception _ default))]
    (max lo (min hi n))))

(defn- view [row]
  (-> row
      (dissoc :created_by :updated_by)
      (update :sources split-csv)
      (update :params split-csv)
      (update :description #(or % ""))
      (assoc :sql (:sql_text row))
      (dissoc :sql_text)))

(defn- row! [query-fn id]
  (or (query-fn :get-logical-view {:tenant_id tenant-id :id id})
      (fail 404 "federation.view_not_found" "逻辑视图不存在")))

(defn- allowed-sources
  "当前用户角色被授权访问的数据源编码集合 (与问数链路使用同一份 datasource_grant)。"
  [query-fn user]
  (let [grants (:datasource-grants (ask/load-policies query-fn tenant-id))]
    (set (mapcat #(get grants %) (:roles user)))))

(defn policy-rules
  "返回当前生效语义版本对应的物理行列策略；没有生效版本时仅保留数据源授权。"
  [{:keys [query-fn releases]} user sources]
  (if-let [release-id (and releases (rel/active-id releases tenant-id))]
    (policy/federation-rules (rel/model-of releases release-id) user
                             (ask/load-policies query-fn tenant-id) sources)
    []))

(defn- datasource-index [query-fn]
  (into {} (map (juxt :code identity)) (query-fn :list-datasource-cards {:tenant_id tenant-id})))

(defn- check-sources!
  "校验声明的数据源存在、未停用, 且当前用户有访问权限。返回去重后的编码。"
  [{:keys [query-fn]} user sources]
  (let [sources (vec (distinct (remove str/blank? (map #(str/trim (str %)) sources))))
        known (datasource-index query-fn)
        allowed (allowed-sources query-fn user)]
    (when (empty? sources)
      (fail 422 "federation.sources_required" "请至少选择一个视图涉及的数据源"))
    (doseq [code sources]
      (when-not (re-matches code-re code)
        (fail 422 "federation.source_code" (str "数据源编码不合法: " code)))
      (let [d (get known code)]
        (when-not d
          (fail 422 "federation.source_unknown" (str "数据源不存在: " code)))
        (when (= "disabled" (:status d))
          (fail 422 "federation.source_disabled" (str "数据源已停用: " code)))
        (when-not (contains? allowed code)
          (fail 403 "federation.source_forbidden" (str "没有数据源 " code " 的访问权限")))))
    sources))

(defn- ensure-view-allowed! [query-fn user v]
  (let [allowed (allowed-sources query-fn user)
        missing (remove allowed (:sources v))]
    (when (seq missing)
      (fail 403 "federation.view_forbidden" (str "没有数据源访问权限: " (str/join "、" missing))))))

(defn- validated-sources [out declared]
  (let [codes (vec (sort (keep :code (:sources out))))]
    (if (seq codes) codes declared)))

;; ---------------------------------------------------------------- 查询
(defn list-all
  "只列出当前用户有权访问的视图 (其全部数据源均已授权)。"
  [{:keys [query-fn] :as deps} user]
  (let [allowed (allowed-sources query-fn user)]
    (->> (query-fn :list-logical-views {:tenant_id tenant-id})
         (map view)
         (filter #(every? allowed (:sources %)))
         vec)))

(defn get-one [{:keys [query-fn] :as deps} user id]
  (let [v (view (row! query-fn id))]
    (ensure-view-allowed! query-fn user v)
    v))

;; ---------------------------------------------------------------- 校验 / 试算
(defn validate-sql
  "SQL 白名单校验 + 数据源解析 (不落库)。"
  [{:keys [ai] :as deps} user {:keys [sql sources]}]
  (when (str/blank? (str sql))
    (fail 422 "federation.sql_empty" "请填写视图 SQL"))
  (let [sources (check-sources! deps user sources)]
    (ai/federation-validate! ai {:sql sql :sources sources})))

(defn preview
  "试算: 直接执行未保存的 SQL, 用于编辑器里的“验证并预览”。"
  [{:keys [query-fn ai] :as deps} user {:keys [sql sources params limit timeout_ms]}]
  (when (str/blank? (str sql))
    (fail 422 "federation.sql_empty" "请填写视图 SQL"))
  (let [sources (check-sources! deps user sources)
        out (ai/federation-query! ai {:sql sql :sources sources :params (or params {})
                                      :limit (clamp limit 1 1000 200)
                                      :timeout_ms (clamp timeout_ms 1000 120000 30000)
                                      :policies (policy-rules deps user sources)})]
    (audit! query-fn user "federation.preview" nil
            {:sources sources :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)})
    out))

;; ---------------------------------------------------------------- 保存 / 修改 / 删除
(defn create! [{:keys [query-fn ai] :as deps} user {:keys [code name description sql sources max_rows timeout_ms status]}]
  (let [code (some-> code str/trim)
        name (some-> name str/trim)
        description (some-> description str/trim)
        status (or status "active")]
    (when-not (and code (re-matches code-re code))
      (fail 422 "federation.code" "编码须为小写字母开头的 2–31 位字母、数字或下划线"))
    (when (str/blank? name)
      (fail 422 "federation.name" "请填写视图名称"))
    (when-not (contains? statuses status)
      (fail 422 "federation.status" "状态只能是 active 或 disabled"))
    (when (query-fn :get-logical-view-by-code {:tenant_id tenant-id :code code})
      (fail 409 "federation.conflict" (str "视图编码已存在: " code)))
    (let [declared (check-sources! deps user sources)
          out (ai/federation-validate! ai {:sql sql :sources declared})
          sources (validated-sources out declared)
          {:keys [id]} (query-fn :insert-logical-view!
                                 {:tenant_id tenant-id :code code :name name :description description :sql sql
                                  :sources (pg-array sources) :params (pg-array (:params out))
                                  :max_rows (clamp max_rows 1 5000 1000)
                                  :timeout_ms (clamp timeout_ms 1000 120000 30000)
                                  :status status :user_id (:id user)})]
      (audit! query-fn user "federation.view_create" id {:code code :sources sources})
      (get-one deps user id))))

(defn update! [{:keys [query-fn ai] :as deps} user id {:keys [code name description sql sources max_rows timeout_ms status]}]
  (let [row (row! query-fn id)
        code (or (some-> code str/trim) (:code row))]
    (when-not (= code (:code row))
      (fail 422 "federation.code_immutable" "视图编码不可修改 (发布的数据 API 与文档按编码引用)"))
    (let [name (or (some-> name str/trim not-empty) (:name row))
          sql (or sql (:sql_text row))
          declared (check-sources! deps user (or sources (split-csv (:sources row))))
          status (or status (:status row))]
      (when-not (contains? statuses status)
        (fail 422 "federation.status" "状态只能是 active 或 disabled"))
      (let [out (ai/federation-validate! ai {:sql sql :sources declared})
            sources (validated-sources out declared)]
        (query-fn :update-logical-view!
                  {:tenant_id tenant-id :id id :name name
                   :description (if (nil? description) (:description row) description)
                   :sql sql :sources (pg-array sources) :params (pg-array (:params out))
                   :max_rows (clamp max_rows 1 5000 (:max_rows row))
                   :timeout_ms (clamp timeout_ms 1000 120000 (:timeout_ms row))
                   :status status :user_id (:id user)})
        (audit! query-fn user "federation.view_update" id {:code code :sources sources})
        (get-one deps user id)))))

(defn delete! [{:keys [query-fn] :as deps} user id]
  (let [v (get-one deps user id)]
    (query-fn :delete-logical-view! {:tenant_id tenant-id :id id})
    (audit! query-fn user "federation.view_delete" id {:code (:code v)})
    {:id id :code (:code v)}))

;; ---------------------------------------------------------------- 查询已保存视图
(defn query-view
  "按保存的 SQL 与限额执行; 参数须与 SQL 中的命名参数完全一致。"
  [{:keys [query-fn ai] :as deps} user id {:keys [params limit]}]
  (let [v (get-one deps user id)]
    (when (= "disabled" (:status v))
      (fail 409 "federation.view_disabled" "视图已停用"))
    (let [out (ai/federation-query! ai {:sql (:sql v) :sources (:sources v) :params (or params {})
                                        :limit (min (clamp limit 1 5000 (:max_rows v)) (:max_rows v))
                                        :timeout_ms (:timeout_ms v)
                                        :policies (policy-rules deps user (:sources v))})]
      (audit! query-fn user "federation.view_query" id
              {:view (:code v) :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)
               :sources (:sources out)})
    out)))

;; ---------------------------------------------------------------- 跨源向导 (指标4 的 4-A4)
(defn- scanned-tables
  "租户下所有已扫描的表 (含数据源编码与字段清单)。"
  [query-fn]
  (let [rows (query-fn :list-schema-table-index {:tenant_id tenant-id})
        cols (query-fn :list-schema-columns {:table_ids (mapv :id rows)})
        by-table (group-by :table_id cols)]
    (vec (for [t rows]
           {:id (:id t) :source (:datasource t) :schema (:schema_name t) :table (:table_name t)
            :table_type (:table_type t) :comment (:comment t)
            :columns (vec (for [c (get by-table (:id t))]
                            {:name (:column_name c) :type (:data_type c) :pk (boolean (:is_pk c))}))}))))

(defn catalog
  "向导用的数据源目录: 当前用户有权访问的数据源 + 已扫描的表与字段。
  没扫描过的数据源表清单为空, 界面据此提示先扫描。"
  [{:keys [query-fn]} user]
  (let [allowed (allowed-sources query-fn user)
        cards (filter #(contains? allowed (:code %)) (query-fn :list-datasource-cards {:tenant_id tenant-id}))
        tables (scanned-tables query-fn)]
    {:sources
     (vec (for [c cards
                 :let [ts (filter #(= (:code c) (:source %)) tables)]]
             {:code (:code c) :name (:name c) :type (:type c) :status (:status c)
              :tables (vec (map (fn [t] {:id (:id t) :schema (:schema t) :table (:table t)
                                         :table_type (:table_type t) :comment (:comment t) :columns (:columns t)})
                                 ts))}))}))

(defn- check-entities!
  "向导选的表与字段必须真的在扫描目录里, 避免拼出不存在的列名。"
  [query-fn entities]
  (let [idx (group-by :source (scanned-tables query-fn))]
    (doseq [e entities]
      (let [code (str (:source e))
            schema (str (:schema e))
            table (str (:table e))
            hit (some (fn [t] (when (and (= table (:table t))
                                         (or (str/blank? schema) (= schema (:schema t))))
                               t))
                       (get idx code))]
        (when-not hit
          (fail 422 "federation.wizard_table"
                (str "数据源 " code " 里没有扫描到表 " (if (str/blank? schema) table (str schema "." table)))))
        (let [cols (set (map :name (:columns hit)))]
          (doseq [c (or (:columns e) (:fields e))]
            (let [n (str (if (map? c) (:name c) c))]
              (when-not (contains? cols n)
                (fail 422 "federation.wizard_column"
                      (str "表 " (if (str/blank? schema) table (str schema "." table)) " 里没有字段 " n)))))))))
  entities)

(defn generate
  "向导配置 → 跨源 SELECT (不落库)。字段与表都对着扫描目录校验, 过滤值走命名参数。"
  [{:keys [query-fn] :as deps} user {:keys [entities joins filters aggregates mode]}]
  (let [entities (vec entities)]
    (when (empty? entities)
      (fail 422 "federation.wizard_no_entity" "至少要选一个实体 (表)"))
    (let [sources (check-sources! deps user (map #(str (:source %)) entities))]
      (check-entities! query-fn entities)
      (wiz/generate {:entities entities :joins joins :filters filters
                     :aggregates aggregates :mode mode}))))
