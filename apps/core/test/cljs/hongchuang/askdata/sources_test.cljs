(ns hongchuang.askdata.sources-test
  "数据源向导校验与数据集页的纯函数 (06 §3.3 §3.7)。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.datasets :as d]
   [hongchuang.askdata.ddl :as ddl]
   [hongchuang.askdata.parse :as parse]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.views.sources :as vs]
   [hongchuang.askdata.pipelines :as pipelines]
   [re-frame.core :as rf]
   [re-frame.db :as rf-db]))

(deftest editing-pipeline-node-keeps-the-graph
  (let [before @rf-db/app-db
        graph {:nodes [{:id "s" :type "source" :config {:datasource "old"}}
                       {:id "q" :type "quality" :config {:condition "id IS NOT NULL"}}]
               :edges [{:id "e" :source "s" :target "q"}]}]
    (try
      (reset! rf-db/app-db {:pipelines {:draft {:graph graph}}})
      (rf/dispatch-sync [::pipelines/update-config "s" :datasource "new_source"])
      (let [updated (get-in @rf-db/app-db [:pipelines :draft :graph])]
        (is (= "new_source" (get-in updated [:nodes 0 :config :datasource])))
        (is (= (second (:nodes graph)) (second (:nodes updated))))
        (is (= (:edges graph) (:edges updated)))
        (is (= #{:nodes :edges} (set (keys updated)))))
      (finally (reset! rf-db/app-db before)))))

(deftest wizard-validation
  (let [ok {:type "postgresql" :name "ERP" :code "erp" :host "h" :port 5432 :database "db" :user "ro" :password "x"}]
    (is (= {} (s/form-errors ok false)))
    (testing "编码: 小写字母开头, 2–31 位"
      (is (:code (s/form-errors (assoc ok :code "E2E") false)))
      (is (:code (s/form-errors (assoc ok :code "1erp") false)))
      (is (:code (s/form-errors (assoc ok :code "e") false)))
      (is (nil? (:code (s/form-errors (assoc ok :code "erp_2") false)))))
    (testing "编辑时编码不校验, 密码可留空"
      (is (= {} (s/form-errors (assoc ok :code "" :password "") true))))
    (is (= #{:host :port :database :user} (set (keys (s/form-errors (assoc ok :host "" :port nil :database " " :user "") false)))))))

(deftest changed-parser-does-not-reuse-detection-preview
  (let [old-frame {:rows [["old"]]}]
    (is (nil? (parse/current-frame {:code "edited parser" :detect {:parse old-frame}})))
    (is (= old-frame (parse/current-frame {:code nil :detect {:parse old-frame}})))
    (is (= {:rows [["new"]]} (parse/current-frame {:code "edited parser" :run {:rows [["new"]]}})))))

(deftest ddl-sample-parsing
  (testing "CSV 支持带引号的逗号、换行、双引号和前导零"
    (is (= {:columns ["id" "name" "code"]
            :rows [["1" "设备, \"一号\"\n第二行" "00123"]]}
           (ddl/parse-sample "id,name,code\n1,\"设备, \"\"一号\"\"\n第二行\",00123"))))
  (testing "TSV 和 JSON 数组"
    (is (= {:columns ["id" "name"] :rows [["1" "中文"]]}
           (ddl/parse-sample "id\tname\n1\t中文")))
    (is (= {:columns ["id" "name"] :rows [["1" "甲"] ["2" nil]]}
           (ddl/parse-sample "[{\"id\":1,\"name\":\"甲\"},{\"id\":2}]"))))
  (testing "拒绝未闭合引号、字段数不一致和重复表头"
    (is (:error (ddl/parse-sample "id,name\n1,\"未闭合")))
    (is (:error (ddl/parse-sample "id,name\n1")))
    (is (:error (ddl/parse-sample "id,id\n1,2")))))

(deftest type-display
  (is (= "varchar(60)" (vs/short-type "character varying(60)")))
  (is (= "timestamp" (vs/short-type "timestamp without time zone")))
  (is (= "timestamptz" (vs/short-type "timestamp with time zone")))
  (is (= "double" (vs/short-type "double precision")))
  (is (= "numeric(14,2)" (vs/short-type "numeric(14,2)"))))

(deftest dataset-helpers
  (is (= "rel.sales_line__sales_order" (d/rel-ref {:from "ds.sales_line" :to "ds.sales_order"})) "与后端 ws/rel-ref 一致")
  (is (= "order_no" (d/slug "Order No")))
  (is (= "c_2024_qty" (d/slug "2024 qty")))
  (is (= "time" (d/guess-type "datetime")))
  (is (= "boolean" (d/guess-type "tinyint(1)")))
  (is (= "categorical" (d/guess-type "character varying(20)")))
  (is (= "numeric" (d/guess-type "numeric(12,2)"))))
