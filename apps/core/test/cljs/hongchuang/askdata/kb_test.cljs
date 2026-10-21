(ns hongchuang.askdata.kb-test
  "知识库页面与按资料回答的纯函数 (06 §3.10 / §3.1)。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.kb :as k]
   [hongchuang.askdata.run :as run]))

(deftest check-file
  (is (nil? (k/check-file "口径手册.docx" 1000)))
  (is (nil? (k/check-file "A.PDF" 1000)) "扩展名不区分大小写")
  (is (re-find #"另存为 \.docx" (k/check-file "旧手册.doc" 1000)))
  (is (re-find #"不支持" (k/check-file "a.exe" 10)))
  (is (re-find #"20 MB" (k/check-file "大.pdf" (inc k/max-bytes))))
  (is (re-find #"空" (k/check-file "空.txt" 0))))

(def result
  {:items [{:id "s1" :type "synonym" :text "营业收入" :target "metric.sales_revenue" :status "new"}
           {:id "s2" :type "synonym" :text "区域" :target "metric.sales_revenue" :status "conflict"}
           {:id "s3" :type "definition" :ref "metric.gross_profit" :text "毛利 = 收入 − 成本" :status "new"}
           {:id "s4" :type "new_metric" :label "回款率" :definition "实际回款 ÷ 应收" :status "new"}]})

(deftest suggestion-selection-and-items
  (testing "默认勾选新的同义词与口径说明, 冲突的与指标候选不勾选"
    (is (= #{"s1" "s3"} (k/default-selection (:items result)))))
  (testing "采纳的内容带上修改过的文字; 清空的跳过; 指标候选不写入"
    (is (= [{:type "synonym" :text "营收入账" :target "metric.sales_revenue"}
            {:type "definition" :ref "metric.gross_profit" :text "毛利 = 收入 − 成本"}]
           (k/apply-items {:result result :checked #{"s1" "s3" "s4"} :edits {"s1" " 营收入账 "}})))
    (is (= [] (k/apply-items {:result result :checked #{"s1"} :edits {"s1" "  "}})))))

(deftest processing
  (is (k/processing? [{:status "indexed"} {:status "pending"}]))
  (is (k/processing? [{:status "parsed"}]))
  (is (not (k/processing? [{:status "indexed"} {:status "failed"}]))))

(deftest citations
  (is (= ["回款率按月统计" [:cite 1] "; 由财务部负责" [:cite 1] [:cite 3] "。"]
         (run/cite-parts "回款率按月统计[1]; 由财务部负责[1][3]。")))
  (is (= "见 [附件[x]" (apply str (run/cite-parts "见 [附件[x]"))) "不是编号的方括号原样保留")
  (is (not-any? vector? (run/cite-parts "见 [附件[x]"))))

(deftest stored-doc-answers
  (let [base {:id "r1" :question "回款率怎么算?" :answer_text "按月统计 [1]"}]
    (testing "按资料回答"
      (let [r (run/from-stored (assoc base :status "succeeded" :intent "doc_answer"
                                      :doc_answer {:mode "llm" :text "按月统计 [1]" :sources [{:n 1 :cited true}]}))]
        (is (= :done (:status r)))
        (is (= "llm" (get-in r [:answer :doc :mode])))))
    (testing "拒答附相关资料"
      (let [r (run/from-stored (assoc base :status "rejected" :doc_answer {:mode "related" :sources [{:n 1 :title "口径手册"}]}))]
        (is (= :rejected (:status r)))
        (is (nil? (get-in r [:answer :doc])))
        (is (= ["口径手册"] (map :title (get-in r [:answer :related]))))))))
