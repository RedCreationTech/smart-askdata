(ns hongchuang.askdata.views.chart
  "ECharts 封装 (form-3 组件) 与 结果表格。图表规格来自 AI Plane 的 chart 事件。"
  (:require
   ["echarts" :as echarts]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.ui :as ui]
   [reagent.core :as r]))

(def palette ["#1F4FD8" "#7C9BEA" "#2F7A4B" "#C27A00" "#C0342B" "#6A6F7A"])

(defn- col-index [result name]
  (first (keep-indexed (fn [i c] (when (= name (:name c)) i)) (:columns result))))

(defn- col [result name] (some #(when (= name (:name %)) %) (:columns result)))

(defn- month-label [v]
  (if (and (string? v) (>= (count v) 10) (= \- (nth v 4)) (= \- (nth v 7)))
    (subs v 0 7)
    v))

(defn- cat-labels
  "月粒度日期 (YYYY-MM-01) 缩写为 YYYY-MM; 同年日期缩写为 MM-DD, 避免类目轴文字重叠。"
  [xs]
  (cond
    (and (seq xs) (every? #(and (string? %) (re-matches #"\d{4}-\d{2}-01" %)) xs))
    (mapv month-label xs)

    (and (seq xs)
         (every? #(and (string? %) (re-matches #"\d{4}-\d{2}-\d{2}" %)) xs)
         (= 1 (count (distinct (map #(subs % 0 4) xs)))))
    (mapv #(subs % 5) xs)

    :else xs))

(defn- all-labels?
  [cats]
  (and (<= (count cats) 12) (every? #(<= (count (str %)) 8) cats)))

(defn- pivot
  "按 x / series / y 把长表透视为多系列; 默认仅勾选峰值最高的前 6 个系列, 其余可在图例中点开。"
  [result {:keys [x series y]}]
  (let [rows (:rows result)
        xi (col-index result x)
        si (col-index result series)
        yi (col-index result (first y))]
    (when (and (some? xi) (some? si) (some? yi))
      (let [xs (->> rows (map #(nth % xi)) distinct (sort-by str) vec)
            x-col (col result x)
            cats (if (= "time" (:kind x-col)) (cat-labels xs) xs)
            lookup (reduce (fn [acc r] (assoc acc [(nth r xi) (nth r si)] (nth r yi))) {} rows)
            grouped (->> rows
                         (group-by #(nth % si))
                         (map (fn [[s rs]] {:s s :peak (reduce max 0 (keep #(nth % yi) rs))}))
                         (sort-by :peak >))
            selected (into {} (map-indexed (fn [i {:keys [s]}] [(str s) (< i 6)]) grouped))]
        {:cats cats
         :selected selected
         :series (mapv (fn [{:keys [s]}]
                         {:name (str s)
                          :data (mapv (fn [x] (get lookup [x s])) xs)})
                       grouped)}))))

(defn option
  "chart spec + 结果集 → ECharts option; 不适合画图时返回 nil。"
  [{:keys [chart_type encoding]} result]
  (let [rows (:rows result)
        pick (fn [name] (let [i (col-index result name)] (mapv #(nth % i) rows)))
        axis-fmt (fn [c] (fn [v] (fmt/value v (:format c))))]
    (case chart_type
      ("bar" "line" "grouped_bar")
      (let [bar? (#{"bar" "grouped_bar"} chart_type)
            type (if bar? "bar" "line")
            ys (filter some? (:y encoding))
            y0 (col result (first ys))
            val-axis {:type "value" :axisLabel {:formatter (axis-fmt y0) :color "#6A6F7A"}
                      :splitLine {:lineStyle {:color "#EFEDE7"}}}
            pivoted (when (:series encoding) (pivot result encoding))]
        (if pivoted
          {:color palette
           :grid {:left 16 :right 24 :top 36 :bottom 8 :containLabel true}
           :tooltip {:trigger "axis" :valueFormatter (axis-fmt y0)}
           :legend {:top 0 :type "scroll" :selected (:selected pivoted) :textStyle {:color "#5B606B"}}
           :xAxis {:type "category" :data (:cats pivoted)
                   :axisLabel {:color "#3A3E48" :interval (if (all-labels? (:cats pivoted)) 0 "auto") :hideOverlap true}}
           :yAxis val-axis
           :series (mapv #(assoc % :type type :barMaxWidth 28 :smooth false :symbolSize 6)
                         (:series pivoted))}
          (let [x (pick (:x encoding))
                horizontal? (:horizontal encoding)
                cats (cat-labels x)
                cat-axis {:type "category" :data cats
                          :axisLabel {:color "#3A3E48" :interval (if (or horizontal? (all-labels? cats)) 0 "auto") :hideOverlap true}}]
            {:color palette
             :grid {:left 16 :right 24 :top 36 :bottom 8 :containLabel true}
             :tooltip {:trigger "axis" :valueFormatter (axis-fmt y0)}
             :legend {:top 0 :textStyle {:color "#5B606B"}}
             :xAxis (if horizontal? val-axis cat-axis)
             :yAxis (if horizontal? (assoc cat-axis :inverse true) val-axis)
             :series (vec (for [y ys :let [c (col result y)]]
                            {:name (:label c) :type type :data (pick y) :barMaxWidth 36
                             :smooth false :symbolSize 6}))})))

      "pie"
      (let [cats (pick (:category encoding))
            vals (pick (:value encoding))
            c (col result (:value encoding))]
        {:color ["#1F4FD8" "#5B7FE6" "#8EA8EE" "#B9C6EE" "#2F7A4B" "#9A5B00"]
         :tooltip {:trigger "item" :valueFormatter (axis-fmt c)}
         :legend {:bottom 0 :textStyle {:color "#5B606B"}}
         :series [{:type "pie" :radius ["45%" "70%"] :label {:formatter "{b} {d}%"}
                   :data (mapv (fn [n v] {:name n :value v}) cats vals)}]})
      nil)))

(defn echart [_opt]
  (let [el (atom nil)
        inst (atom nil)
        on-resize #(some-> @inst .resize)]
    (r/create-class
     {:display-name "echart"
      :component-did-mount
      (fn [this]
        (let [c (echarts/init @el)]
          (reset! inst c)
          (.setOption c (clj->js (second (r/argv this))))
          (.addEventListener js/window "resize" on-resize)))
      :component-did-update
      (fn [this _] (some-> @inst (.setOption (clj->js (second (r/argv this))) true)))
      :component-will-unmount
      (fn [_]
        (.removeEventListener js/window "resize" on-resize)
        (some-> @inst .dispose))
      :reagent-render
      (fn [_] [:div.chart {:ref #(reset! el %)}])})))

(defn kpi [spec result]
  (let [row (first (:rows result))
        enc (:encoding spec)
        vs (keep #(col result %) (or (seq (:values enc)) [(:value enc)]))
        d (some-> (:delta enc) (#(col result %)))
        dv (when d (nth row (col-index result (:name d))))]
    [:div.kpi {:style {:display "flex" :gap "48px" :flexWrap "wrap" :alignItems "flex-start"}}
     (for [[i v] (map-indexed vector vs)]
       ^{:key (:name v)}
       [:div
        [:> ui/Statistic {:title (:label v)
                          :value (fmt/value (nth row (col-index result (:name v))) (:format v))}]
        (when (and d (zero? i))
          [:> ui/Text {:type (cond (nil? dv) "secondary" (pos? dv) "danger" (neg? dv) "success" :else "secondary")}
           (:label d) " " (fmt/pct-change dv)])])]))

(defn- cell [c v]
  (if (and (= "compare" (:kind c)) (re-find #"_pct$" (str (:compare c))))
    (fmt/pct-change v)
    (fmt/value v (:format c))))

(defn table
  "结果表 (antd Table)。数值列右对齐, 行数多时分页。"
  [result & [{:keys [page-size size] :or {page-size 10 size "small"}}]]
  (let [cols (:columns result)
        rows (:rows result)
        num? #(#{"metric" "compare"} (:kind %))]
    [:<>
     [:> ui/Table
      {:size size
       :rowKey "__k"
       :pagination (if (> (count rows) page-size) {:pageSize page-size :size "small" :showSizeChanger false} false)
       :scroll {:x "max-content"}
       :columns (clj->js (for [[j c] (map-indexed vector cols)]
                           {:title (:label c) :dataIndex (str "c" j) :key (str "c" j)
                            :align (if (num? c) "right" "left")
                            :render (fn [v] (cell c v))}))
       :dataSource (clj->js (for [[i row] (map-indexed vector rows)]
                              (into {"__k" i} (map-indexed (fn [j v] [(str "c" j) v]) row))))}]
     (when (:truncated result) [:> ui/Text {:type "secondary"} "结果已截断, 仅显示部分行。"])]))
