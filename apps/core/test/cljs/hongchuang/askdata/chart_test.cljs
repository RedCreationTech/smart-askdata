(ns hongchuang.askdata.chart-test
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.views.chart :as chart]))

(def monthly-result
  {:columns [{:name "proj" :kind "dimension" :label "检测项目"}
             {:name "metric_time" :kind "time" :label "时间(month)"}
             {:name "rev" :kind "metric" :label "营业收入" :format {:unit "元"}}]
   :rows [["乙项目" "2026-02-01" 120.0]
          ["甲项目" "2026-01-01" 200.0]
          ["乙项目" "2026-01-01" 90.0]
          ["甲项目" "2026-02-01" 180.0]]})

(deftest multi-series-line-pivots-and-sorts-months
  (let [opt (chart/option {:chart_type "line"
                           :encoding {:x "metric_time" :y ["rev"] :series "proj"}}
                          monthly-result)]
    (is (= ["2026-01" "2026-02"] (get-in opt [:xAxis :data])))
    (is (= [{:name "甲项目" :type "line" :data [200.0 180.0] :barMaxWidth 28 :smooth false :symbolSize 6}
            {:name "乙项目" :type "line" :data [90.0 120.0] :barMaxWidth 28 :smooth false :symbolSize 6}]
           (get-in opt [:series])))
    (is (= {"甲项目" true "乙项目" true} (get-in opt [:legend :selected])))))

(deftest grouped-bar-renders-lab-by-staff
  (let [result {:columns [{:name "lab" :kind "dimension" :label "实验室"}
                          {:name "staff" :kind "dimension" :label "员工姓名"}
                          {:name "hours" :kind "metric" :label "有效工时" :format {:unit "小时"}}]
                :rows [["力学实验室" "甲" 120.0]
                       ["力学实验室" "乙" 110.0]
                       ["可靠性实验室" "丙" 95.0]]}
        opt (chart/option {:chart_type "grouped_bar"
                           :encoding {:x "lab" :series "staff" :y ["hours"]}}
                          result)]
    (is (= ["力学实验室" "可靠性实验室"] (get-in opt [:xAxis :data])))
    (is (= ["bar" "bar" "bar"] (map :type (get-in opt [:series]))))
    (is (= ["甲" "乙" "丙"] (map :name (get-in opt [:series]))))
    (is (= [120.0 nil] (get-in opt [:series 0 :data])))
    (is (= [110.0 nil] (get-in opt [:series 1 :data])))
    (is (= [nil 95.0] (get-in opt [:series 2 :data])))))

(deftest legend-defaults-to-top-6-series
  (let [rows (vec (for [i (range 8)] [(str "项目" i) "2026-01-01" (* (inc i) 10.0)]))
        result {:columns (:columns monthly-result) :rows rows}
        opt (chart/option {:chart_type "line"
                           :encoding {:x "metric_time" :y ["rev"] :series "proj"}}
                          result)
        sel (get-in opt [:legend :selected])]
    (testing "8 个项目全部保留在图例中, 默认只勾选峰值最高的 6 个"
      (is (= 8 (count (get-in opt [:series]))))
      (is (= 6 (count (filter true? (vals sel)))))
      (is (false? (get sel "项目0")))
      (is (true? (get sel "项目7"))))))

(deftest single-series-monthly-line-shortens-month-buckets
  (let [rows (vec (for [m (range 1 12)] [(str "2026-" (when (< m 10) "0") m "-01") (* m 100.0)]))
        result {:columns [{:name "metric_time" :kind "time" :label "时间(month)"}
                          {:name "rev" :kind "metric" :label "营业收入" :format {:unit "元"}}]
                :rows rows}
        opt (chart/option {:chart_type "line" :encoding {:x "metric_time" :y ["rev"]}} result)]
    (is (= (mapv #(str "2026-" (when (< % 10) "0") % "-01") (range 1 12)) (mapv first rows)))
    (is (= (mapv #(str "2026-" (when (< % 10) "0") %) (range 1 12)) (get-in opt [:xAxis :data])))
    (is (= 0 (get-in opt [:xAxis :axisLabel :interval])))
    (is (true? (get-in opt [:xAxis :axisLabel :hideOverlap])))))

(deftest daily-date-labels-and-long-category-fallback
  (testing "同年日粒度缩写为 MM-DD, 跨年仅保留完整日期"
    (let [base {:columns [{:name "d" :kind "time" :label "日期"}
                          {:name "rev" :kind "metric" :label "营业收入"}]}]
      (is (= ["11-01" "11-02"]
             (get-in (chart/option {:chart_type "line" :encoding {:x "d" :y ["rev"]}}
                                   (assoc base :rows [["2026-11-01" 1.0] ["2026-11-02" 2.0]]))
                     [:xAxis :data])))
      (is (= ["2025-12-31" "2026-01-01"]
             (get-in (chart/option {:chart_type "line" :encoding {:x "d" :y ["rev"]}}
                                   (assoc base :rows [["2025-12-31" 1.0] ["2026-01-01" 2.0]]))
                     [:xAxis :data]))))
  (testing "长类目名不强制全量显示, 交由 hideOverlap 自动抽稀"
    (let [opt (chart/option {:chart_type "bar" :encoding {:x "equip" :y ["hours"]}}
                            {:columns [{:name "equip" :kind "dimension" :label "设备"}
                                       {:name "hours" :kind "metric" :label "停机时长"}]
                             :rows [["疲劳试验机10号" 12.0] ["高低温试验箱02号" 8.0]]})]
      (is (= "auto" (get-in opt [:xAxis :axisLabel :interval])))
      (is (true? (get-in opt [:xAxis :axisLabel :hideOverlap])))))))
