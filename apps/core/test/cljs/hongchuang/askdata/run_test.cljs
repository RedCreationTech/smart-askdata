(ns hongchuang.askdata.run-test
  "用录制的 SSE 事件序列回放答案卡片状态机 (07 §5 前端测试)。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.run :as run]
   [hongchuang.askdata.sse :as sse]))

(def recorded
  "id: 1\nevent: run\ndata: {\"run_id\":\"run_1\",\"release_id\":1,\"as_of\":\"2026-09-23\"}\n\nid: 2\nevent: stage\ndata: {\"stage\":\"understanding\",\"message\":\"正在理解问题…\"}\n\nid: 3\nevent: plan\ndata: {\"plan\":{\"metrics\":[{\"ref\":\"metric.sales_revenue\"}]},\"labels\":{\"metric.sales_revenue\":\"销售收入\"}}\n\nid: 4\nevent: result\ndata: {\"columns\":[],\"rows\":[[1]],\"row_count\":1}\n\nid: 5\nevent: answer\ndata: {\"text\":\"ok\"}\n\nid: 6\nevent: done\ndata: {\"timings\":{\"total_ms\":583}}\n\n")

(deftest sse-parser-handles-split-chunks
  (let [[a rest-a] (sse/parse-chunk (subs recorded 0 150))
        [b rest-b] (sse/parse-chunk (str rest-a (subs recorded 150)))]
    (is (= [:run :stage :plan :result :answer :done] (map :event (concat a b))))
    (is (= "" rest-b))
    (is (= "run_1" (get-in (first a) [:data :run_id])))))

(deftest replay-successful-run
  (let [[events _] (sse/parse-chunk recorded)
        final (reduce (fn [r {:keys [event data]}] (run/apply-event r event data)) (run/new-run "tmp" "q") events)]
    (is (= "run_1" (:id final)))
    (is (= :done (:status final)))
    (is (= "ok" (get-in final [:answer :text])))
    (is (= 583 (get-in final [:timings :total_ms])))))

(deftest terminal-states-survive-done
  (testing "拒绝/澄清/错误之后收到 done 不会被改成 done"
    (doseq [[ev data st] [[:answer {:text "x" :reject {:reason "policy_denied"}} :rejected]
                          [:clarify {:question "?"} :clarify]
                          [:error {:code "x"} :error]]]
      (is (= st (-> (run/new-run "t" "q") (run/apply-event ev data) (run/apply-event :done {}) :status))))))

(deftest number-format-matches-backend
  (is (= "250.4 万元" (fmt/value 2504290.0 {:unit "元"})))
  (is (= "1.23 亿元" (fmt/value 123000000 {:unit "元"})))
  (is (= "97.7%" (fmt/value 0.9773 {:unit "%" :decimals 1})))
  (is (= "↑29.5%" (fmt/pct-change 0.2954)))
  (is (= "2026-08-01 ~ 2026-08-31" (fmt/window-label ["2026-08-01" "2026-09-01"]))))
