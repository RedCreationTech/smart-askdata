(ns hongchuang.askdata.seed
  "把 Demo 语义模型 (demo/semantic_model.json) 发布为 Release, 并写入 Demo 用户 / 数据源 / 权限。

  数据源清单是声明式的: 连接地址写在模型文件里 ({{环境变量}}, 由 demo/render_model.py 按本机端口渲染),
  密码不进文件 —— 每条数据源用 password_env 声明取哪个环境变量, 这里读出来加密后写入 secret_ciphertext。

  REPL:  (seed/seed-demo! (:db.sql/query-fn state/system) file (:askdata/secrets state/system))
  CLI:   clj -X:dev hongchuang.askdata.seed/run :file '\"/rendered/semantic_model.json\"'"
  (:require
   [buddy.hashers :as hashers]
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.secrets :as secrets]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)
(def demo-password "demo123")

(defn- ->json [x] (json/write-value-as-string x))

(defn- seed-datasource!
  "登记一条数据源; password_env 指向的环境变量有值时加密保存密码 (测试里没有 secrets 组件, 只登记连接)。"
  [query-fn secrets {:keys [code conn password_env max_rows timeout_ms] :as ds}]
  (let [{:keys [id]} (query-fn :upsert-datasource! {:tenant_id tenant-id :code code :name (:name ds)
                                                    :type (:type ds) :conn (->json conn)
                                                    :max_rows (or max_rows 50000) :timeout_ms (or timeout_ms 30000)})
        password (when (and secrets (some? password_env)) (System/getenv password_env))]
    (when-not (str/blank? password)
      (query-fn :update-datasource-secret! {:tenant_id tenant-id :id id
                                            :secret (secrets/encrypt (:key secrets) password (secrets/aad tenant-id code))}))))

(defn seed-demo!
  ([query-fn] (seed-demo! query-fn "../../demo/semantic_model.json" nil))
  ([query-fn file] (seed-demo! query-fn file nil))
  ([query-fn file secrets]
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
       (seed-datasource! query-fn secrets ds))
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
  "clj -X 入口: 启动 test/dev 配置中的数据库组件后写入种子数据。
  file 应指向 demo/render_model.py 渲染过的模型 (未渲染时数据源连不上, 密码也不会写入)。"
  [{:keys [file profile] :or {file "../../demo/semantic_model.json" profile :dev}}]
  (let [start (requiring-resolve 'hongchuang.askdata.core/start-app)
        system (start {:opts {:profile profile}})]
    (try
      (println (seed-demo! (:db.sql/query-fn system) file (:askdata/secrets system)))
      (finally ((requiring-resolve 'hongchuang.askdata.core/stop-app))))))
