(ns hongchuang.askdata.views.labels
  "中文名称建议对话框: 表格列出对象、当前英文名称、模型建议 (可修改), 勾选后批量采纳。"
  (:require
   [goog.object :as gobj]
   [hongchuang.askdata.labels :as l]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn labels-modal []
  (let [{:keys [open? loading? saving? items model error checked edits] :as st} @(rf/subscribe [::l/state])
        by-ref (into {} (map (juxt :ref identity)) items)
        rec #(get by-ref (gobj/get % "ref"))
        n (count (l/chosen st))]
    (when open?
      [:> ui/Modal {:open true :width 920 :title "补全中文名称" :destroyOnHidden true
                    :onCancel #(rf/dispatch [::l/close])
                    :okText (str "采纳 " n " 个") :cancelText "取消" :okButtonProps #js {:disabled (zero? n)}
                    :confirmLoading (boolean saving?) :onOk #(rf/dispatch [::l/apply])}
       (cond
         loading? [:div.labels-loading [:> ui/Spin {:description "大模型正在看表名、字段名和样本值…"} [:div {:style {:height 80}}]]]
         error [:> ui/TransientAlert {:type "warning" :showIcon true :title error}]
         (empty? items) [:> ui/Alert {:type "success" :showIcon true :title "所有数据集和维度都已经有中文名称"}]
         :else
         [:<>
          [:> ui/Alert {:type "info" :showIcon true :class "toolbar"
                        :title (str "由大模型 " model " 根据表名、字段名、类型和样本值给出, 请检查后采纳")
                        :description "改动写入工作区草稿, 发布后生效; 模型看不出含义的没有建议, 默认不勾选, 可以手工填写。"}]
          [:> ui/Table
           {:rowKey "ref" :size "small" :pagination (when (> (count items) 12) #js {:pageSize 12 :showSizeChanger false})
            :rowSelection #js {:selectedRowKeys (clj->js checked)
                               :onChange (fn [ks] (rf/dispatch-sync [::l/check (js->clj ks)]) (r/flush))}
            :dataSource (clj->js (map #(select-keys % [:ref]) items))
            :columns
            (clj->js
             [{:title "对象" :key "o" :width 230
               :render (fn [_ x] (let [x (rec x)]
                                   (ui/el [:div.table-cell
                                           [:span [:> ui/Tag {} (if (= "dataset" (:kind x)) "数据集" "维度")]
                                            [:span.mono-sm (if (= "dataset" (:kind x)) (:name x) (str (:table x) "." (:name x)))]]
                                           (when (:table_label x) [:span.cell-sub (str "所在: " (:table_label x))])])))}
              {:title "当前名称" :key "c" :width 150 :render (fn [_ x] (ui/el [:span.mono-sm (:current (rec x))]))}
              {:title "建议名称" :key "s" :width 200
               :render (fn [_ x] (let [x (rec x)]
                                   (ui/el [:> ui/Input {:size "small" :aria-label (str "名称 " (:ref x))
                                                        :value (get edits (:ref x) (or (:suggested x) ""))
                                                        :placeholder "看不出含义, 可手工填写"
                                                        :status (when-not (or (:suggested x) (seq (get edits (:ref x)))) "warning")
                                                        :onChange #(do (rf/dispatch-sync [::l/edit (:ref x) (.. % -target -value)]) (r/flush))}])))}
              {:title "参考" :key "r"
               :render (fn [_ x] (let [x (rec x)]
                                   (ui/el [:div.label-ref
                                           (when (:data_type x) [:span.mono-sm (:data_type x)])
                                           (for [v (:samples x)] ^{:key v} [:> ui/Tag {:class "sample-tag"} (str v)])
                                           (when (:comment x) [:span.cell-sub (str "注释: " (:comment x))])])))}])}]])])))
