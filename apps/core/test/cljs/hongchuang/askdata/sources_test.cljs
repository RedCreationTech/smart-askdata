(ns hongchuang.askdata.sources-test
  "数据源向导校验与数据集页的纯函数 (06 §3.3 §3.7)。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.datasets :as d]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.views.sources :as vs]))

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
