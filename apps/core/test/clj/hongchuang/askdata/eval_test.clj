(ns hongchuang.askdata.eval-test
  "端到端评测: 汇总 (纯函数) + 导入用例 → 后台逐题走真实问数链路 → 结果与汇总 (askdata_test 库 + 桩 AI Plane)。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.eval :as ev]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(use-fixtures :once (system-fixture))

(deftest summarize-results
  (is (= {:total 3 :done 3 :passed 2 :failed 1 :duration_ms 60
          :by_tag {"basic" {:total 2 :passed 1} "time" {:total 1 :passed 1}}
          :by_check {"result" 1}}
         (ev/summarize [{:tags ["basic"] :passed true :checks [{:name "intent" :ok true}] :duration_ms 10}
                        {:tags ["basic"] :passed false :checks [{:name "result" :ok false}] :duration_ms 20}
                        {:tags ["time"] :passed true :checks [] :duration_ms 30}]
                       {:total 3}))))

(def plans-by-question (into {} (map (fn [[_ p]] [(:question p) p])) (fx/acceptance-plans)))

(defrecord StubAI [signer cases]
  ai/AIPlane
  (plan! [_ req]
    {:plan (assoc (get plans-by-question (:question req)) :release_id (:release_id req))
     :normalized_question (:question req) :llm_calls []})
  (execute! [_ signed]
    (assert (sign/verify signer signed))
    {:sql "SELECT 1" :params {} :datasource "erp" :row_count 1 :truncated false :warnings []
     :columns [{:name "sales_revenue"}] :rows [[1.0]]})
  (narrate! [_ _] {:text "ok" :highlights [] :followups [] :chart {:chart_type "bar"} :llm_calls []})
  (eval-parse! [_ _] {:cases cases})
  (eval-check! [_ {:keys [expect actual]}]
    {:checks [{:name "intent" :ok (= (:intent expect) (:intent actual)) :message ""}]})
  (health! [_] {:llm nil :embedding nil}))

(defn- test-db? []
  (= "askdata_test" (:db (jdbc/execute-one! (:db.sql/connection (system-state)) ["SELECT current_database() AS db"]
                                            {:builder-fn rs/as-unqualified-maps}))))

(deftest run-cases-end-to-end
  (if-not (test-db?)
    (println "跳过 eval-test/run-cases-end-to-end: 当前不是 askdata_test 库")
    (let [sys (system-state)
          query-fn (:db.sql/query-fn sys)
          _ (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
          q (key (first plans-by-question))
          cases [{:code "ZT01" :title "应通过" :question q :as_user "admin" :as_of "2026-09-23" :history [] :tags ["t"]
                  :expect {:intent "metric_query"} :compare {}}
                 {:code "ZT02" :title "期望写错" :question q :as_user "zhangwei" :as_of "2026-09-23" :history [q] :tags ["t"]
                  :expect {:intent "clarify"} :compare {}}]
          deps {:query-fn query-fn :signer (:askdata/signer sys) :releases (:askdata/releases sys)
                :ai (->StubAI (:askdata/signer sys) cases)}
          admin (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "lisi"})))]
      (try
        (testing "导入: 按 code 新增, 再导入是更新"
          (is (= {:total 2 :created 2 :updated 0} (ev/import-cases! deps admin "yaml")))
          (is (= {:total 2 :created 0 :updated 2} (ev/import-cases! deps admin "yaml")))
          (is (= ["zhangwei"] (map :as_user (filter #(= "ZT02" (:code %)) (ev/list-cases query-fn))))))
        (testing "运行: 后台逐题执行, 写入结果与汇总"
          (let [{:keys [id total]} (ev/start! deps admin {:case_codes ["ZT01" "ZT02"] :notes "单测"})
                _ (is (= 2 total))
                run (loop [n 0]
                      (let [r (ev/get-run query-fn id)]
                        (if (and (= "running" (:status r)) (< n 100)) (do (Thread/sleep 100) (recur (inc n))) r)))
                by-code (into {} (map (juxt :code identity)) (:results run))]
            (is (= "failed" (:status run)))
            (is (= {:total 2 :done 2 :passed 1 :failed 1} (select-keys (:summary run) [:total :done :passed :failed])))
            (is (= {:t {:total 2 :passed 1}} (get-in run [:summary :by_tag])))
            (is (:passed (by-code "ZT01")))
            (is (= #{"intent" "trace"} (set (map :name (get-in by-code ["ZT01" :checks])))))
            (is (= "bar" (get-in by-code ["ZT01" :actual :chart])))
            (is (not (:passed (by-code "ZT02"))))
            (testing "以用例的提问人身份提问, 审计里标注评测"
              (let [row (jdbc/execute-one! (:db.sql/connection sys)
                                           ["SELECT r.user_id, a.detail->>'eval_case' AS c FROM askdata.query_run r
                                             JOIN askdata.audit_log a ON a.object_id = r.id AND a.action = 'ask'
                                             WHERE r.id = ?" (get-in by-code ["ZT02" :run_id])]
                                           {:builder-fn rs/as-unqualified-maps})]
                (is (= "ZT02" (:c row)))
                (is (= (:id (query-fn :get-user-by-username {:tenant_id 1 :username "zhangwei"})) (:user_id row)))))
            (testing "用例列表带最近一次结果"
              (is (= [true false] (map :last_passed (filter #(#{"ZT01" "ZT02"} (:code %)) (ev/list-cases query-fn))))))))
        (finally
          (jdbc/execute! (:db.sql/connection sys) ["DELETE FROM askdata.eval_case WHERE tenant_id = 1 AND code LIKE 'ZT%'"]))))))
