(ns hongchuang.askdata.admin-test
  "管理 (06 §3.9): 用户与属性、行级策略开关与模拟、指标授权、审计过滤、问数运营 (askdata_test 库 + 桩 AI Plane)。"
  (:require
   [clojure.string :as str]
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.admin :as adm]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(use-fixtures :once (system-fixture))

(def plans-by-question (into {} (map (fn [[_ p]] [(:question p) p])) (fx/acceptance-plans)))
(def q-by-region "上个月各大区销售收入排名")
(def q-clarify "最近业绩怎么样?")

(defrecord StubAI [signer]
  ai/AIPlane
  (plan! [_ req]
    {:plan (assoc (get plans-by-question (:question req)) :release_id (:release_id req))
     :normalized_question (:question req) :llm_calls []})
  (execute! [_ signed]
    (assert (sign/verify signer signed))
    {:sql "SELECT 1" :params {} :datasource "erp" :row_count 1 :truncated false :warnings []
     :columns [{:name "sales_revenue"}] :rows [[1.0]]})
  (narrate! [_ _] {:text "ok" :highlights [] :followups [] :chart {:chart_type "bar"} :llm_calls []}))

(defn- conn [] (:db.sql/connection (system-state)))
(defn- sql1 [& q] (jdbc/execute-one! (conn) (vec q) {:builder-fn rs/as-unqualified-maps}))

(defn- test-db? [] (= "askdata_test" (:db (sql1 "SELECT current_database() AS db"))))

(defn- thrown-data [f] (try (f) nil (catch clojure.lang.ExceptionInfo e (assoc (ex-data e) :message (ex-message e)))))

(defn- deps []
  (let [sys (system-state)
        query-fn (:db.sql/query-fn sys)]
    (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
    {:query-fn query-fn :signer (:askdata/signer sys) :releases (:askdata/releases sys)
     :ai (->StubAI (:askdata/signer sys))}))

(defn- cleanup! []
  (jdbc/execute! (conn) ["DELETE FROM askdata.user_role WHERE user_id IN (SELECT id FROM askdata.app_user WHERE username LIKE 't\\_%')"])
  (jdbc/execute! (conn) ["DELETE FROM askdata.app_user WHERE username LIKE 't\\_%'"])
  (jdbc/execute! (conn) ["DELETE FROM askdata.metric_grant WHERE selector = 'metric.sales_revenue'"])
  (jdbc/execute! (conn) ["DELETE FROM askdata.eval_case WHERE code LIKE 'T-%'"]))

(deftest users-roles-policies-and-simulate
  (if-not (test-db?)
    (println "跳过 admin-test: 当前不是 askdata_test 库")
    (let [{:keys [query-fn] :as d} (deps)
          admin (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "admin"})))
          policy (first (filter #(= "销售按大区隔离" (:name %)) (:row_policies (adm/policies d))))
          save-policy! #(adm/save-row-policy! d admin (merge (select-keys policy [:id :name :role_id :dim_ref :op :value_expr :exempt_role_ids])
                                                             {:datasources (get-in policy [:scope :datasources])} %))]
      (cleanup!)
      (try
        (testing "新建用户: 属性清洗 (去空、去重、非法键丢弃), 角色写入, 审计带属性"
          (let [u (adm/save-user! query-fn admin {:username "t_south" :display_name " 华南销售 " :password "secret-123"
                                                  :roles ["analyst"] :attributes {:regions [" 华南大区 " "华南大区" ""] "BAD KEY" "x"}})]
            (is (= {:username "t_south" :display_name "华南销售" :roles ["analyst"] :attributes {:regions ["华南大区"]} :status "active"}
                   (select-keys u [:username :display_name :roles :attributes :status])))
            (is (= {"regions" ["华南大区"]}
                   (-> (sql1 "SELECT CAST(detail AS text) AS detail FROM askdata.audit_log WHERE action = 'user.create' ORDER BY id DESC LIMIT 1")
                       :detail hongchuang.askdata.semantic.workspace/->data :attributes (update-keys name))))))
        (testing "校验: 用户名重复 409, 密码太短 / 角色不存在 / 停用自己 → 422"
          (is (= 409 (:status (thrown-data #(adm/save-user! query-fn admin {:username "t_south" :display_name "x" :password "secret-123" :roles ["analyst"]})))))
          (is (= "密码至少 8 位" (:message (thrown-data #(adm/save-user! query-fn admin {:username "t_x" :display_name "x" :password "short" :roles ["analyst"]})))))
          (is (str/starts-with? (:message (thrown-data #(adm/save-user! query-fn admin {:username "t_x" :display_name "x" :password "secret-123" :roles ["nope"]})))
                                "角色不存在"))
          (is (= "不能停用自己" (:message (thrown-data #(adm/save-user! query-fn admin {:id (:id admin) :display_name "管理员" :roles ["admin"] :status "disabled"}))))))
        (let [south (:id (query-fn :get-user-by-username {:tenant_id 1 :username "t_south"}))
              sim #(adm/simulate d {:user_id south :question %})]
          (testing "修改用户: 密码留空不改"
            (let [before (:password_hash (sql1 "SELECT password_hash FROM askdata.app_user WHERE id = ?" south))]
              (adm/save-user! query-fn admin {:id south :display_name "华南销售" :roles ["analyst"] :attributes {:regions ["华南大区"]}})
              (is (= before (:password_hash (sql1 "SELECT password_hash FROM askdata.app_user WHERE id = ?" south))))))
          (testing "模拟: 行级策略按用户属性注入过滤"
            (let [{:keys [plan decision user]} (sim q-by-region)]
              (is (= ["华南大区"] (get-in user [:attributes :regions])))
              (is (= ["销售收入"] (:metrics plan)))
              (is (= "approved" (:result decision)))
              (is (= [["dim.region" ["华南大区"]]] (map (juxt :ref :values) (:injected decision))))
              (is (str/includes? (:injected_summary decision) "华南大区"))))
          (testing "停用策略后立即生效: 不再注入; 取值校验"
            (save-policy! {:enabled false})
            (is (empty? (get-in (sim q-by-region) [:decision :injected])))
            (save-policy! {:enabled true})
            (is (seq (get-in (sim q-by-region) [:decision :injected])))
            (is (= 422 (:status (thrown-data #(save-policy! {:value_expr "华南大区"})))))
            (is (= 422 (:status (thrown-data #(save-policy! {:dim_ref "dim.nope"}))))))
          (testing "指标授权: deny 优先, 删除后恢复"
            (is (= 422 (:status (thrown-data #(adm/add-metric-grant! query-fn admin {:role "analyst" :selector "sales" :effect "deny"})))))
            (adm/add-metric-grant! query-fn admin {:role "analyst" :selector "metric.sales_revenue" :effect "deny"})
            (let [{:keys [decision]} (sim q-by-region)]
              (is (= "denied" (:result decision)))
              (is (str/includes? (:message decision) "销售收入")))
            (adm/delete-metric-grant! query-fn admin (:id (first (filter #(= "metric.sales_revenue" (:selector %)) (:metric_grants (adm/policies d))))))
            (is (= "approved" (get-in (sim q-by-region) [:decision :result]))))
          (testing "澄清类问题不需要审批"
            (is (nil? (:decision (sim q-clarify))))))
        (testing "审计: 前缀过滤 (policy.* 同时匹配 policy.row.save 等), 操作人过滤, 分页总数"
          (let [{:keys [items total actions]} (adm/audit-log query-fn {:action "policy" :actor_id (:id admin) :size 10})]
            (is (every? #(str/starts-with? (:action %) "policy.") items))
            (is (>= total 4))
            (is (some #{"policy.metric_grant.delete"} (map :action items)))
            (is (some #{"user.create"} actions))
            (is (map? (:detail (first items))))))
        (finally
          (save-policy! {:enabled true})
          (cleanup!))))))

(deftest problem-runs-and-case-from-run
  (if-not (test-db?)
    (println "跳过 admin-test: 当前不是 askdata_test 库")
    (let [{:keys [query-fn] :as d} (deps)
          admin (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "admin"})))
          zw (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "zhangwei"})))
          real (ask/ask! d zw {:question q-clarify} (fn [_ _]))
          by-eval (ask/ask! d zw {:question q-clarify :audit-tag {:eval_run 999999 :eval_case "X"}} (fn [_ _]))]
      (cleanup!)
      (try
        (testing "问数运营: 澄清的问题在列表里, 评测产生的问答不在"
          (let [ids (set (map :id (adm/problem-runs query-fn {:kind "clarified" :days 1})))]
            (is (contains? ids real))
            (is (not (contains? ids by-eval))))
          (let [r (first (filter #(= real (:id %)) (adm/problem-runs query-fn {})))]
            (is (= "clarified" (:status r)))
            (is (str/starts-with? (:reason r) "澄清: "))))
        (testing "问答追溯: 带名称的计划与审计; 没有 sql.view 不返回 SQL; 查看他人问答记审计 run.view"
          (let [t (adm/run-trace d admin real)]
            (is (= {:username "zhangwei"} (select-keys (:user t) [:username])))
            (is (= "clarified" (:status t)))
            (is (some? (:clarify t)))
            (is (= ["ask"] (map :action (filter #(= "ask" (:action %)) (:audit t))))))
          (let [viewer {:id (:id admin) :permissions #{"eval.run"}}]
            (is (not (contains? (adm/run-trace d viewer real) :sql_text))))
          (is (some #(= "run.view" (:action %)) (:audit (adm/run-trace d admin real))))
          (is (= 404 (:status (thrown-data #(adm/run-trace d admin "run_nope"))))))
        (testing "加为验收用例: 沿用提问人与基准日; 编号校验"
          (is (= 422 (:status (thrown-data #(adm/case-from-run! query-fn admin {:run_id real :code "中文" :expect_intent "clarify"})))))
          (is (= {:code "T-OPS1" :created true} (select-keys (adm/case-from-run! query-fn admin {:run_id real :code "T-OPS1" :expect_intent "clarify"})
                                                               [:code :created])))
          (let [c (sql1 "SELECT question, as_user, expected_intent, tags FROM askdata.eval_case WHERE code = 'T-OPS1'")]
            (is (= [q-clarify "zhangwei" "clarify"] ((juxt :question :as_user :expected_intent) c))))
          (is (false? (:created (adm/case-from-run! query-fn admin {:run_id real :code "T-OPS1" :expect_intent "clarify"})))))
        (finally (cleanup!))))))
