(ns hongchuang.askdata.seed
  "把 Demo 语义模型 (demo/semantic_model.json) 发布为 Release, 并写入 Demo 用户 / 数据源 / 权限。

  REPL:  (seed/seed-demo! (:db.sql/query-fn state/system))
  CLI:   clj -X:dev hongchuang.askdata.seed/run :file '\"../../demo/semantic_model.json\"'"
  (:require
   [buddy.hashers :as hashers]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)
(def demo-password "demo123")

(defn- ->json [x] (json/write-value-as-string x))

(defn seed-demo!
  ([query-fn] (seed-demo! query-fn "../../demo/semantic_model.json"))
  ([query-fn file]
   (let [model   (json/read-value (slurp file) json/keyword-keys-object-mapper)
         label   (get-in model [:release :version_label] "demo-v1")
         snap    (dissoc model :security)
         existing (query-fn :find-release-by-label {:tenant_id tenant-id :version_label label})
         release-id (or (:id existing)
                        (:id (query-fn :insert-release! {:tenant_id tenant-id :version_label label
                                                         :snapshot (->json snap)
                                                         :snapshot_hash (sign/sha256 (sign/canonical-json snap))
                                                         :notes (get-in model [:release :notes])
                                                         :validation (->json {:ok true :source "seed"})
                                                         :published_by nil})))]
     (query-fn :set-active-release! {:tenant_id tenant-id :release_id release-id :switched_by nil})
     ;; 工作区为空时导入, 供指标管理界面编辑 (已有编辑不覆盖)
     (ws/import-snapshot! query-fn snap nil)
     (doseq [ds (:datasources model)]
       (query-fn :upsert-datasource! {:tenant_id tenant-id :code (:code ds) :name (:name ds) :type (:type ds)
                                      :conn (->json (:conn ds)) :max_rows (:max_rows ds 50000)
                                      :timeout_ms (:timeout_ms ds 30000)}))
     (let [{:keys [users datasource_grants metric_grants row_policies]} (:security model)]
       (doseq [u users]
         (let [{:keys [id]} (query-fn :upsert-user! {:tenant_id tenant-id :username (:username u)
                                                    :display_name (:display_name u)
                                                    :password_hash (hashers/derive demo-password)
                                                    :attributes (->json (:attributes u))})]
           (doseq [r (:roles u)]
             (query-fn :add-user-role! {:user_id id :tenant_id tenant-id :role r}))))
       (query-fn :clear-datasource-grants! {:tenant_id tenant-id})
       (doseq [[role dss] datasource_grants, ds dss]
         (query-fn :add-datasource-grant! {:tenant_id tenant-id :role (name role) :datasource ds}))
       ;; 演示环境可能已通过数据源页登记更多异构库；重放种子不能把这些库从管理员/建模师权限中抹掉。
       (doseq [ds (query-fn :list-datasource-cards {:tenant_id tenant-id})
               role ["admin" "modeler"]]
         (query-fn :grant-datasource-to-role! {:tenant_id tenant-id :role role :datasource_id (:id ds)}))
       (query-fn :clear-metric-grants! {:tenant_id tenant-id})
       ;; admin / modeler 默认可见全部指标
       (doseq [role ["admin" "modeler"]]
         (query-fn :add-metric-grant! {:tenant_id tenant-id :role role :selector "*" :effect "allow"}))
       (doseq [g metric_grants]
         (query-fn :add-metric-grant! {:tenant_id tenant-id :role (:role g) :selector (:selector g) :effect (:effect g)}))
       (query-fn :clear-row-policies! {:tenant_id tenant-id})
       (doseq [p row_policies]
         (query-fn :add-row-policy! {:tenant_id tenant-id :name (:name p) :role (:role p) :dim_ref (:dim_ref p)
                                     :op (:op p) :value_expr (:value_expr p) :scope (->json (:scope p {}))})))
     (log/info "Demo 数据已写入, release" release-id)
     {:release_id release-id :users (map :username (get-in model [:security :users])) :password demo-password})))

(defn run
  "clj -X 入口: 启动 test/dev 配置中的数据库组件后写入种子数据。"
  [{:keys [file profile] :or {file "../../demo/semantic_model.json" profile :dev}}]
  (let [start (requiring-resolve 'hongchuang.askdata.core/start-app)
        system (start {:opts {:profile profile}})]
    (try
      (println (seed-demo! (:db.sql/query-fn system) file))
      (finally ((requiring-resolve 'hongchuang.askdata.core/stop-app))))))
