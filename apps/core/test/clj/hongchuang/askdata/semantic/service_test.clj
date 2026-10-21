(ns hongchuang.askdata.semantic.service-test
  "工作区编辑 → 发布 → 回滚 的集成测试 (真实元数据库 + 桩 AI Plane)。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.semantic.service :as svc]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [jsonista.core :as json]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set]))

(defn- only-on-test-db
  "这些测试会发布/回滚版本。REPL 中复用的是 dev 系统时跳过, 避免污染 dev 库;
  完整运行请用 clj -M:test (askdata_test 库)。"
  [f]
  (let [db (:db (jdbc/execute-one! (:db.sql/connection (system-state)) ["SELECT current_database() AS db"]
                                   {:builder-fn next.jdbc.result-set/as-unqualified-maps}))]
    (if (= "askdata_test" db)
      (f)
      (println "跳过 semantic.service-test: 当前连接的是" db "而不是 askdata_test"))))

(use-fixtures :once (fn [f] ((system-fixture) #(only-on-test-db f))))

(defrecord StubAI [validation calls]
  ai/AIPlane
  (plan! [_ _] (throw (ex-info "not used" {})))
  (execute! [_ _] (throw (ex-info "not used" {})))
  (narrate! [_ _] (throw (ex-info "not used" {})))
  (preview! [_ signed] (swap! calls conj [:preview signed]) {:rows [[1]] :columns []})
  (validate-model! [_ req] (swap! calls conj [:validate req]) @validation))

(defn- deps [validation]
  (let [sys (system-state)
        query-fn (:db.sql/query-fn sys)]
    (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
    {:query-fn query-fn :releases (:askdata/releases sys) :signer (:askdata/signer sys)
     :ai (->StubAI (atom validation) (atom []))}))

(defn- user [query-fn username]
  (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username username}))))

(defn- unique [prefix] (str prefix (System/currentTimeMillis)))

(deftest edit-publish-rollback
  (let [{:keys [query-fn releases] :as d} (deps {:ok true :errors [] :warnings []})
        lisi (user query-fn "lisi")
        ref (unique "metric.t")
        before (rel/active-id releases 1)]
    (testing "新建指标进入工作区, 出现在待发布变更中"
      (ws/create-object! query-fn (:id lisi) "metric"
                         {:ref ref :label "测试净收入" :type "derived"
                          :expr "{metric.sales_revenue} - {metric.return_amount}" :definition_text "测试"})
      (is (some #(= ref (:ref %)) (:added (svc/changes d)))))
    (testing "发布: 生成新 Release 并激活, 变更清零"
      (let [{:keys [release_id]} (svc/publish! d lisi {:version_label (unique "t-") :notes "测试发布"})]
        (is (= release_id (rel/active-id releases 1)))
        (is (rel/has-ref? (rel/model-of releases release_id) ref))
        (is (not-any? #(= ref (:ref %)) (:added (svc/changes d))))))
    (testing "回滚: 切回原版本, 新指标重新变为待发布"
      (svc/activate! d lisi before)
      (is (= before (rel/active-id releases 1)))
      (is (some #(= ref (:ref %)) (:added (svc/changes d)))))
    (testing "乐观锁: 用旧 revision 保存会冲突"
      (let [obj {:ref ref :label "测试净收入" :type "derived" :expr "{metric.sales_revenue}"}]
        (ws/update-object! query-fn (:id lisi) "metric" obj 1 "改")
        (is (thrown-with-msg? clojure.lang.ExceptionInfo #"已被其他人修改"
                              (ws/update-object! query-fn (:id lisi) "metric" obj 1 "再改")))))
    (testing "废弃: 清理直接指向它的同义词, 并记入历史"
      (query-fn :insert-term! {:tenant_id 1 :text (str "测试词" ref) :kind "synonym" :target (json/write-value-as-string ref)
                               :source "manual" :created_by (:id lisi)})
      (let [{:keys [terms_removed revision]} (ws/deprecate! query-fn (:id lisi) ref 2)]
        (is (= 1 terms_removed))
        (is (= 3 revision))
        (is (not-any? #(= ref (:target %)) (ws/load-terms query-fn)))
        (is (= "废弃" (:change_note (first (query-fn :object-history {:tenant_id 1 :ref ref})))))))))

(deftest candidate-release-then-activate
  (let [{:keys [query-fn releases] :as d} (deps {:ok true :errors [] :warnings []})
        lisi (user query-fn "lisi")
        ref (unique "metric.c")
        before (rel/active-id releases 1)
        status-of (fn [r] (:status (query-fn :get-object {:tenant_id 1 :ref r})))
        row-of (fn [id] (some #(when (= id (:id %)) %) (query-fn :list-releases {:tenant_id 1})))]
    (ws/create-object! query-fn (:id lisi) "metric"
                       {:ref ref :label "候选测试" :type "derived" :expr "{metric.sales_revenue}" :definition_text "测试"})
    (testing "activate=false: 生成候选版本, 不影响问数, 工作区对象仍是草稿"
      (let [{:keys [release_id activated]} (svc/publish! d lisi {:version_label (unique "cand-") :activate false})]
        (is (false? activated))
        (is (= before (rel/active-id releases 1)))
        (is (rel/has-ref? (rel/model-of releases release_id) ref) "候选版本可以按 id 加载 (评测用)")
        (is (nil? (:activated_at (row-of release_id))))
        (is (= "draft" (status-of ref)))
        (testing "激活候选版本: 生效并记录激活时间; 工作区没再改过, 草稿随之标为已发布"
          (svc/activate! d lisi release_id)
          (is (= release_id (rel/active-id releases 1)))
          (is (some? (:activated_at (row-of release_id))))
          (is (= "ready" (status-of ref))))))
    (testing "工作区在候选版本之后又改过: 激活不把新草稿标为已发布"
      (let [{:keys [release_id]} (svc/publish! d lisi {:version_label (unique "cand-") :activate false})
            ref2 (unique "metric.c2")]
        (ws/create-object! query-fn (:id lisi) "metric" {:ref ref2 :label "之后的草稿" :type "derived" :expr "{metric.sales_revenue}"})
        (svc/activate! d lisi release_id)
        (is (= "draft" (:status (query-fn :get-object {:tenant_id 1 :ref ref2}))))
        (ws/deprecate! query-fn (:id lisi) ref2 1)))
    (svc/activate! d lisi before)))

(deftest publish-blocked-by-validation
  (let [{:keys [query-fn] :as d} (deps {:ok false :errors [{:ref "metric.x" :code "model.explain_failed" :message "列不存在"}]})
        lisi (user query-fn "lisi")]
    (let [e (try (svc/publish! d lisi {:version_label (unique "bad-")}) nil
                 (catch clojure.lang.ExceptionInfo e e))]
      (is (= 422 (:status (ex-data e))))
      (is (= "model.explain_failed" (:code (first (:errors (ex-data e)))))))))

(deftest preview-is-signed-and-approved
  (let [{:keys [query-fn ai] :as d} (deps {:ok true})
        lisi (user query-fn "lisi")]
    (svc/preview! d lisi {:metric {:ref "metric.p_test" :label "试算" :type "derived"
                                   :expr "{metric.sales_revenue} - {metric.return_amount}"}
                          :dimension "dim.region" :time "last_month"})
    (let [[_ signed] (first @(:calls ai))]
      (is (hongchuang.askdata.plan.sign/verify (:signer d) signed))
      (is (re-find #"metric\.p_test" (:payload signed)) "草稿指标随快照一起签名传给 AI Plane"))))
