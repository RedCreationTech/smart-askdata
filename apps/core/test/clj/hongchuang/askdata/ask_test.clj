(ns hongchuang.askdata.ask-test
  "问数编排集成测试: 真实元数据库 + 桩 AI Plane。验证事件序列、签名、注入过滤、trace 与审计。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [jsonista.core :as json]))

(use-fixtures :once (system-fixture))

(def canned-result
  {:sql "SELECT 1" :params {} :datasource "erp" :row_count 1 :truncated false :warnings []
   :columns [{:name "sales_revenue" :ref "metric.sales_revenue" :kind "metric" :label "销售收入"}]
   :rows [[1.0]]})

(defrecord StubAI [signer plans calls]
  ai/AIPlane
  (plan! [_ req]
    (swap! calls conj [:plan req])
    {:plan (assoc (get plans (:question req)) :release_id (:release_id req)) :normalized_question (:question req)
     :llm_calls []})
  (execute! [_ signed]
    (assert (sign/verify signer signed) "签名无效")
    (swap! calls conj [:execute (json/read-value (:payload signed) json/keyword-keys-object-mapper)])
    canned-result)
  (narrate! [_ _] {:text "ok" :highlights [] :followups [] :chart {:chart_type "kpi"} :llm_calls []}))

(defn- deps []
  (let [sys (system-state)
        query-fn (:db.sql/query-fn sys)]
    (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
    {:query-fn query-fn :signer (:askdata/signer sys) :releases (:askdata/releases sys)}))

(def plans-by-question
  (into {} (map (fn [[_ p]] [(:question p) p])) (fx/acceptance-plans)))

(defn- run-case! [username question]
  (let [{:keys [query-fn] :as d} (deps)
        calls (atom [])
        stub (->StubAI (:signer d) plans-by-question calls)
        uid (:id (query-fn :get-user-by-username {:tenant_id 1 :username username}))
        user (ask/load-user query-fn uid)
        events (atom [])
        run-id (ask/ask! (assoc d :ai stub) user {:question question} (fn [e data] (swap! events conj [e data])))]
    {:events @events :calls @calls :run (query-fn :get-run {:id run-id :tenant_id 1})
     :audit (map :action (query-fn :audit-actions-for {:tenant_id 1 :object_id run-id}))}))

(deftest successful-run
  (let [{:keys [events calls run audit]} (run-case! "admin" "上个月各大区销售收入")]
    (is (= [:run :stage :plan :stage :sql :result :stage :chart :answer :done] (map first events)))
    (is (= "succeeded" (:status run)))
    (is (some? (:plan_hash run)))
    (is (= ["ask" "plan.approve" "sql.execute"] audit))
    (testing "管理员不注入过滤"
      (is (empty? (get-in (second (second calls)) [:approved :injected_filters]))))))

(deftest row-policy-injected-and-signed
  (let [{:keys [calls]} (run-case! "zhangwei" "上个月各大区销售收入")
        payload (second (first (filter #(= :execute (first %)) calls)))]
    (is (= [{:ref "dim.region" :op "in" :values ["华东大区"] :policy_id 1}]
           (mapv #(update % :policy_id (constantly 1)) (get-in payload [:approved :injected_filters]))))
    (is (re-matches #"\d{4}-\d{2}-\d{2}" (get-in payload [:approved :as_of])))))

(deftest policy-denied-never-executes
  (let [{:keys [events calls run audit]} (run-case! "zhangwei" "上个月华北大区的销售收入")]
    (is (= "policy_denied" (get-in (some #(when (= :answer (first %)) (second %)) events) [:reject :reason])))
    (is (not-any? #(= :execute (first %)) calls))
    (is (= "rejected" (:status run)))
    (is (some #{"plan.deny"} audit))
    (is (not-any? #{"sql.execute"} audit))))

(deftest clarify-ends-without-execution
  (let [{:keys [events run]} (run-case! "admin" "最近业绩怎么样?")]
    (is (= [:run :stage :clarify :done] (map first events)))
    (is (= "clarified" (:status run)))))

(deftest invalid-plan-from-ai-is-rejected-by-core
  (let [{:keys [query-fn] :as d} (deps)
        bad (assoc (get plans-by-question "上个月销售收入是多少?") :metrics [{:ref "metric.nope"}])
        stub (->StubAI (:signer d) {"x" bad} (atom []))
        uid (:id (query-fn :get-user-by-username {:tenant_id 1 :username "admin"}))
        events (atom [])]
    (ask/ask! (assoc d :ai stub) (ask/load-user query-fn uid) {:question "x"} (fn [e data] (swap! events conj [e data])))
    (is (= "plan.unknown_ref" (:code (some #(when (= :error (first %)) (second %)) @events))))))
