(ns hongchuang.askdata.plan.schema-test
  "契约测试: 与 AI Plane 共用 contracts/queryplan。Core 负责 V1 (结构) / V2 (引用); V3–V9 由 AI Plane 校验。"
  (:require
   [clojure.java.io :as io]
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.plan.schema :as schema]
   [hongchuang.askdata.semantic.release :as rel]))

(deftest acceptance-plans-pass-v1-v2
  (let [m (fx/demo-model)]
    (doseq [[code plan] (fx/acceptance-plans)]
      (is (empty? (schema/validate plan #(rel/has-ref? m %))) (str code)))))

(deftest invalid-contracts
  (let [m (fx/demo-model)
        files (->> (.listFiles (io/file fx/repo-root "contracts/queryplan"))
                   (filter #(.endsWith (.getName %) ".invalid.json")))]
    (is (seq files))
    (doseq [f files
            :let [{:keys [plan expect_code description]} (fx/read-json (str "contracts/queryplan/" (.getName f)))
                  codes (set (map :code (schema/validate plan #(rel/has-ref? m %))))]]
      (testing (.getName f)
        (if (#{"plan.schema" "plan.unknown_ref"} expect_code)
          (is (contains? codes expect_code) description)
          ;; 语义规则 (V3–V9) 由 AI Plane 负责: Core 侧结构必须合法
          (is (empty? codes) description))))))
