(ns hongchuang.askdata.policy-test
  "计划级 Policy Guard (03 §6.1) 与验收用例 Q20 / N03 / N04 对应。"
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.policy :as policy]))

(defn- approve [username code & {:keys [plan policies]}]
  (policy/approve (fx/demo-model) (fx/demo-user username) (or policies (fx/demo-policies))
                  (or plan (get (fx/acceptance-plans) code))))

(deftest admin-is-not-restricted
  (let [r (approve "admin" :N03)]
    (is (= :approved (:decision r)))
    (is (empty? (:injected r)))))

(deftest row-policy-injects-region-for-sales-rep
  (testing "N03: 张伟问各大区销售收入 → 注入 大区 in [华东大区]"
    (let [r (approve "zhangwei" :N03)]
      (is (= :approved (:decision r)))
      (is (= [{:ref "dim.region" :op "in" :values ["华东大区"] :policy_id 1}] (:injected r))))))

(deftest user-filter-outside-scope-is-denied
  (testing "Q20: 张伟问华北大区 → 明确拒绝, 而不是返回空结果"
    (let [r (approve "zhangwei" :Q20)]
      (is (= :denied (:decision r)))
      (is (= :row (:rule r)))
      (is (re-find #"华北大区" (:message r))))))

(deftest financial-metric-denied-for-analyst
  (testing "N04: 销售代表不可见财务口径 (毛利率)"
    (let [r (approve "zhangwei" :N04)]
      (is (= :denied (:decision r)))
      (is (= :metric (:rule r))))))

(deftest scope-limits-row-policy-to-erp
  (testing "策略 scope 只含 erp: 生产数据不受大区限制"
    (let [r (approve "zhangwei" :Q14)]
      (is (= :approved (:decision r)))
      (is (empty? (:injected r))))))

(deftest unreachable-dimension-fails-closed
  (testing "策略作用于所有数据源时, 生产指标无法按大区限制 → 拒绝"
    (let [p (update-in (fx/demo-policies) [:row-policies 0] assoc :scope {})
          r (approve "zhangwei" :Q14 :policies p)]
      (is (= :denied (:decision r)))
      (is (re-find #"无法按" (:message r))))))

(deftest wildcard-attribute-means-unrestricted
  (let [r (approve "qa_wang" :N03)]
    (is (= :approved (:decision r)))
    (is (empty? (:injected r)))))

(deftest missing-attribute-is-denied
  (let [r (policy/approve (fx/demo-model) (assoc (fx/demo-user "zhangwei") :attributes {})
                          (fx/demo-policies) (get (fx/acceptance-plans) :N03))]
    (is (= :denied (:decision r)))))

(deftest datasource-grant-required
  (let [p (assoc-in (fx/demo-policies) [:datasource-grants "analyst"] #{"erp"})
        r (approve "zhangwei" :Q14 :policies p)]
    (is (= :denied (:decision r)))
    (is (= :datasource (:rule r)))))

(deftest clarify-and-reject-pass-through
  (is (= :approved (:decision (approve "zhangwei" :Q19))))
  (is (= :approved (:decision (approve "zhangwei" :N02)))))

;; ---------------------------------------------------------------- 列级策略
(defn- with-columns [& ps] (assoc (fx/demo-policies) :column-policies (vec ps)))

(deftest column-mask-for-role
  (testing "Q08 按客户分组: 业务分析师对客户名称脱敏 → 通过并带 column_masks; 管理员不受影响"
    (let [ps (with-columns {:role "analyst" :dim_ref "dim.customer_name" :mode "mask"})
          r (approve "zhangwei" :Q08 :policies ps)]
      (is (= :approved (:decision r)))
      (is (= [{:ref "dim.customer_name" :mode "mask"}] (:column_masks r)))
      (is (re-find #"大区 华东大区；按你的数据权限, 结果中“客户”已脱敏" (policy/access-summary (fx/demo-model) r)))
      (is (empty? (:column_masks (approve "admin" :Q08 :policies ps)))))))

(deftest column-deny-and-filter-on-masked
  (testing "deny: 用到这个维度就拒绝"
    (let [r (approve "zhangwei" :Q08 :policies (with-columns {:role nil :dim_ref "dim.customer_name" :mode "deny"}))]
      (is (= :denied (:decision r)))
      (is (= :column (:rule r)))
      (is (= "你没有查看“客户”的权限" (:message r)))))
  (testing "脱敏的维度不能用来筛选 (否则能用筛选试探原值)"
    (let [plan (assoc (get (fx/acceptance-plans) :Q08) :filters [{:ref "dim.customer_name" :op "=" :values ["某医院"]}])
          r (approve "zhangwei" nil :plan plan :policies (with-columns {:role "analyst" :dim_ref "dim.customer_name" :mode "mask"}))]
      (is (= :denied (:decision r)))
      (is (re-find #"不能按它筛选" (:message r))))))

(deftest column-mode-precedence
  (let [m (assoc-in (fx/demo-model) [:dimensions "dim.customer_name" :sensitive] "mask")
        u (fx/demo-user "zhangwei")
        with-columns* (fn [ps] (assoc (fx/demo-policies) :column-policies ps))]
    (testing "维度 sensitive 是默认; 所有角色的策略覆盖它; 角色专属策略优先"
      (is (= "mask" (policy/column-mode m u (with-columns*  []) "dim.customer_name")))
      (is (= "allow" (policy/column-mode m u (with-columns* [{:role nil :dim_ref "dim.customer_name" :mode "allow"}]) "dim.customer_name")))
      (is (= "deny" (policy/column-mode m u (with-columns* [{:role nil :dim_ref "dim.customer_name" :mode "allow"}
                                                            {:role "analyst" :dim_ref "dim.customer_name" :mode "deny"}]) "dim.customer_name"))))
    (testing "多个角色取最宽松的"
      (is (= "allow" (policy/column-mode m (update u :roles conj "modeler")
                                         (with-columns* [{:role "analyst" :dim_ref "dim.customer_name" :mode "deny"}
                                                         {:role "modeler" :dim_ref "dim.customer_name" :mode "allow"}])
                                         "dim.customer_name"))))))

(deftest federation-rules-fail-closed-when-dimension-cannot-map
  (let [policies (assoc-in (fx/demo-policies) [:row-policies 0 :dim_ref] "dim.missing")
        rules (policy/federation-rules (fx/demo-model) (fx/demo-user "zhangwei") policies #{"erp"})
        rule (first rules)]
    (is (= "row" (:kind rule)))
    (is (true? (:required rule)))
    (is (= "erp" (:source rule)))
    (is (nil? (:table rule)))))

(deftest federation-rules-resolve-to-physical-tables
  (let [model (fx/demo-model)
        user (fx/demo-user "zhangwei")
        policies (assoc (fx/demo-policies) :column-policies
                        [{:role "analyst" :dim_ref "dim.customer_name" :mode "mask"}])
        rules (policy/federation-rules model user policies #{"erp"})
        region (first (filter #(= "dim.region" (:ref %)) rules))
        customer (first (filter #(= "dim.customer_name" (:ref %)) rules))]
    (is (= {:kind "row" :required true :source "erp" :schema "public" :table "region"
            :column "region_name" :values ["华东大区"] :policy_id 1 :ref "dim.region"}
           region))
    (is (= "column" (:kind customer)))
    (is (= "mask" (:mode customer)))
    (is (= "customer" (:table customer)))
    (is (= "customer_name" (:column customer)))))
