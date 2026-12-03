(ns hongchuang.askdata.views.datasets
  "数据集与关系 (06 §3.3): 数据集列表 / 关系图两种视图 + 抽屉里调整标签、主键、默认时间、明细字段, 维度与关系的增改废弃。
  关系图: 节点按数据源着色, 边标注基数, 结构问题标红; 打开 “连线” 后从一个数据集拖到另一个即新建关系。
  所有修改是工作区草稿, 顶部横幅提示发布。"
  (:require
   ["@antv/g6" :refer [Graph]]
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.datasets :as d]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.labels :as l]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.model :as model]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(declare drawer graph-view)

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))
(defn- opts [pairs] (clj->js (for [[v l] pairs] {:value v :label l})))
(def type-name (into {} d/dim-types))

(defn- status-badge [{:keys [status pending]}]
  (let [[s t] (cond
                (and pending (= "deprecated" status)) ["error" "废弃 · 待发布"]
                (= "deprecated" status) ["default" "已废弃"]
                pending ["warning" "草稿"]
                :else ["success" "已发布"])]
    [:> ui/Badge {:status s :text t}]))

(defn- source-text [{:keys [definition]}]
  (let [{:keys [schema table kind sql label]} (:source definition)]
    (cond (= "sql" kind) (str "SQL: " (subs (str sql) 0 (min 40 (count (str sql)))) "…")
          (= "graph_node" kind) (str "Neo4j 节点标签: " label)
          :else (str schema "." table))))

;; ---------------------------------------------------------------- 列表
(defn datasets-page []
  (let [{:keys [loading? error q show-deprecated? view data]} @(rf/subscribe [::d/state])
        graph? (= "graph" view)
        english (count (filter #(and (not= "deprecated" (:status %)) (l/needs-label? (:label %)))
                               (concat (:datasets data) (:dimensions data))))
        {:keys [items total deprecated]} @(rf/subscribe [::d/rows])
        by-ref (into {} (map (juxt :ref identity)) items)
        rec #(get by-ref (gobj/get % "ref"))]
    [:div.page
     [model/changes-banner]
     [:> ui/Card {:title (ui/el [:span "数据集 " [:> ui/Text {:type "secondary"} (str total " 个")]])
                  :extra (ui/el [:> ui/Space {}
                                 (when (pos? english)
                                   [:> ui/Tooltip {:title "有的数据集或维度直接用了英文表名、列名; 让大模型给出中文名称, 确认后采纳"}
                                    [:> ui/Button {:icon (ui/i :edit) :onClick #(rf/dispatch [::l/open nil])}
                                     (str "补全中文名称 (" english ")")]])
                                 [:> ui/Button {:icon (ui/i :source) :onClick #(rf/dispatch [::ev/navigate :sources {}])}
                                  "从数据源生成"]])}
      [:> ui/Flex {:gap 16 :align "center" :class "toolbar"}
       [:> ui/Segmented {:aria-label "视图" :value (if graph? "graph" "table")
                         :options (clj->js [{:value "table" :label "列表"} {:value "graph" :label "关系图"}])
                         :onChange #(rf/dispatch [::d/set-view %])}]
       (when-not graph?
         [:> ui/Search {:id "dataset-search" :aria-label "搜索数据集" :allowClear true :style {:maxWidth 360}
                        :placeholder "搜索名称、ref、表名、数据源" :value (or q "")
                        :onChange #(sync! [::d/set-q (.. % -target -value)])}])
       [:span.grow]
       [:label.switch-label
        [:> ui/Switch {:size "small" :checked (boolean show-deprecated?) :onChange #(rf/dispatch [::d/show-deprecated %])}]
        (str " 显示已废弃 (" deprecated ")")]]
      (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "toolbar"}])
      (if graph?
       [graph-view]
       [:> ui/Table
       {:rowKey "ref" :size "middle" :loading (boolean loading?)
        :pagination {:pageSize 20 :hideOnSinglePage true :showSizeChanger false}
        :onRow (fn [r] #js {:onClick #(rf/dispatch [::d/open (gobj/get r "ref")]) :style #js {:cursor "pointer"}})
        :dataSource (clj->js (map #(select-keys % [:ref]) items))
        :columns
        (clj->js
         [{:title "名称" :key "label" :width 180
           :sorter (fn [a b] (compare (:label (rec a)) (:label (rec b))))
           :render (fn [_ r] (ui/el [:a.metric-link {:role "button"} (:label (rec r))]))}
          {:title "ref" :key "ref" :render (fn [_ r] (ui/el [:code (gobj/get r "ref")]))}
          {:title "数据源" :key "ds" :width 110
           :filters (for [c (distinct (map #(get-in % [:definition :datasource]) items))] {:text c :value c})
           :onFilter (fn [v r] (= v (get-in (rec r) [:definition :datasource])))
           :render (fn [_ r] (ui/el [:> ui/Tag {} (get-in (rec r) [:definition :datasource])]))}
          {:title "来源" :key "src" :render (fn [_ r] (ui/el [:span.mono-sm (source-text (rec r))]))}
          {:title "维度" :key "dims" :width 70 :align "right" :render (fn [_ r] (:dim_count (rec r)))}
          {:title "关系" :key "rels" :width 70 :align "right" :render (fn [_ r] (:rel_count (rec r)))}
          {:title "指标" :key "metrics" :width 70 :align "right" :render (fn [_ r] (:metric_count (rec r)))}
          {:title "状态" :key "status" :width 130 :render (fn [_ r] (ui/el [status-badge (rec r)]))}
          {:title "最近修改" :key "updated" :width 150 :render (fn [_ r] (fmt/datetime (:updated_at (rec r))))}])}])]
     [drawer]]))

;; ---------------------------------------------------------------- 抽屉: 基本信息
(defn- basic-form [{:keys [form dirty? dimensions all-dimensions columns saving? dataset]}]
  (let [live (remove #(= "deprecated" (:status %)) dimensions)
        ;; 明细字段也可以取关联数据集的维度 (如订单明细里的客户名称), 本数据集的排在前面
        dim-opts (clj->js (for [x (sort-by #(not= (:ref dataset) (get-in % [:definition :dataset]))
                                           (remove #(= "deprecated" (:status %)) all-dimensions))]
                            {:value (:ref x) :label (str (:label x) " · " (:ref x))}))
        col-opts (clj->js (for [c (:items columns)] {:value (:column_name c) :label (:column_name c)}))]
    [:> ui/Card {:size "small" :title "基本信息"
                 :extra (ui/el [:> ui/Space {}
                                (when dirty? [:> ui/Button {:size "small" :onClick #(rf/dispatch [::d/open (:ref dataset)])} "撤销"])
                                [:> ui/Button {:size "small" :type "primary" :icon (ui/i :save) :disabled (not dirty?)
                                               :loading (boolean saving?) :onClick #(rf/dispatch [::d/save-dataset])} "保存"]])}
     [:> ui/Form {:layout "vertical" :requiredMark false}
      [:> ui/Row {:gutter 16}
       [:> ui/Col {:span 12}
        [:> ui/FormItem {:label "名称" :htmlFor "dset-label" :extra "问数结果和编辑器里显示的业务名称"}
         [:> ui/Input {:id "dset-label" :value (:label form) :onChange #(sync! [::d/edit-form :label (.. % -target -value)])}]]]
       [:> ui/Col {:span 12}
        [:> ui/FormItem {:label "主键" :htmlFor "dset-pk" :extra "明细去重与关系校验使用"}
         [:> ui/Select {:id "dset-pk" :mode "tags" :value (clj->js (:primary_key form)) :options col-opts
                        :onChange #(sync! [::d/edit-form :primary_key (vec (js->clj %))])}]]]]
      [:> ui/Row {:gutter 16}
       [:> ui/Col {:span 12}
        [:> ui/FormItem {:label "默认时间维度" :htmlFor "dset-time" :extra "指标没有指定时间维度时, 按它过滤“今年”“上个月”"}
         [:> ui/Select {:id "dset-time" :allowClear true :placeholder "不设置" :value (not-empty (:default_time_dimension form))
                        :options (clj->js (for [x live :when (= "time" (get-in x [:definition :type]))]
                                            {:value (:ref x) :label (str (:label x) " · " (:ref x))}))
                        :onChange #(sync! [::d/edit-form :default_time_dimension (or % "")])}]]]
       [:> ui/Col {:span 12}
        [:> ui/FormItem {:label "明细字段" :htmlFor "dset-detail" :extra "“列出明细”类问题默认展示的列"}
         [:> ui/Select {:id "dset-detail" :mode "multiple" :value (clj->js (:detail_fields form)) :options dim-opts
                        :optionFilterProp "label"
                        :onChange #(sync! [::d/edit-form :detail_fields (vec (js->clj %))])}]]]]]]))

;; ---------------------------------------------------------------- 抽屉: 维度
(defn- dim-row-actions [{:keys [ref edits status revision]}]
  (if (= "deprecated" status)
    [:> ui/Text {:type "secondary"} "—"]
    [:> ui/Space {:size 4}
     (when (seq edits)
       [:<>
        [:> ui/Button {:size "small" :type "primary" :onClick #(rf/dispatch [::d/save-dim ref])} "保存"]
        [:> ui/Button {:size "small" :type "text" :onClick #(rf/dispatch [::d/reset-dim ref])} "撤销"]])
     [:> ui/Popconfirm {:title "废弃这个维度?" :description "发布后问数不再能按它分析; 同义词会一并删除。"
                        :okText "废弃" :okButtonProps #js {:danger true} :cancelText "取消"
                        :onConfirm #(rf/dispatch [::d/deprecate :dimensions ref])}
      [:> ui/Button {:size "small" :type "text" :danger true :aria-label (str "废弃维度 " ref) :icon (ui/i :delete)}]]]))

(defn- new-dim-row [{:keys [new-dim columns dimensions]}]
  (let [used (set (map #(get-in % [:definition :expr]) dimensions))
        cols (remove #(used (:column_name %)) (:items columns))
        ok? (and (re-matches #"^dim\.[a-z][a-z0-9_]*$" (str (:ref new-dim)))
                 (not (str/blank? (:label new-dim))) (not (str/blank? (:expr new-dim))))]
    [:div.new-row
     [:> ui/Flex {:gap 8 :wrap true :align "center"}
      (if (seq (:items columns))
        [:> ui/Select {:aria-label "字段" :placeholder "选择字段" :style {:width 180} :showSearch true
                       :value (not-empty (:expr new-dim))
                       :options (clj->js (for [c cols] {:value (:column_name c) :label (:column_name c)}))
                       :onChange #(sync! [::d/new-dim-column %])}]
        [:> ui/Input {:aria-label "字段或表达式" :placeholder "字段或 SQL 表达式" :style {:width 180} :value (:expr new-dim)
                      :onChange #(sync! [::d/edit-new-dim :expr (.. % -target -value)])}])
      [:> ui/Input {:aria-label "维度名称" :placeholder "名称, 如 客户类型" :style {:width 150} :value (:label new-dim)
                    :onChange #(sync! [::d/edit-new-dim :label (.. % -target -value)])}]
      [:> ui/Select {:aria-label "维度类型" :style {:width 96} :value (:type new-dim) :options (opts d/dim-types)
                     :onChange #(sync! [::d/edit-new-dim :type %])}]
      [:> ui/Input {:aria-label "维度 ref" :class "mono" :style {:width 200} :value (:ref new-dim)
                    :onChange #(sync! [::d/edit-new-dim :ref (.. % -target -value)])}]
      [:> ui/Button {:type "primary" :size "small" :disabled (not ok?) :onClick #(rf/dispatch [::d/add-dim])} "添加"]
      [:> ui/Button {:size "small" :type "text" :onClick #(rf/dispatch [::d/new-dim nil])} "取消"]]]))

(defn- dims-card [{:keys [dimensions new-dim] :as detail}]
  (let [by-ref (into {} (map (juxt :ref identity)) dimensions)
        rec #(get by-ref (gobj/get % "ref"))
        val (fn [x k] (get (merge (:definition x) (:edits x)) k))]
    [:> ui/Card {:size "small" :title (str "维度 (" (count (remove #(= "deprecated" (:status %)) dimensions)) ")")
                 :extra (when-not new-dim
                          (ui/el [:> ui/Button {:size "small" :icon (ui/i :plus)
                                                :onClick #(rf/dispatch [::d/new-dim {:type "categorical" :ref "dim." :label "" :expr ""}])}
                                  "添加维度"]))}
     (when new-dim [new-dim-row detail])
     [:> ui/Table
      {:rowKey "ref" :size "small" :pagination false
       :rowClassName (fn [r] (if (= "deprecated" (:status (rec r))) "row-muted" ""))
       :dataSource (clj->js (map #(select-keys % [:ref]) (sort-by #(= "deprecated" (:status %)) dimensions)))
       :columns
       (clj->js
        [{:title "名称" :key "label" :width 170
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el (if (= "deprecated" (:status x))
                                       [:span (:label x)]
                                       [:> ui/Input {:size "small" :aria-label (str "维度名称 " (:ref x)) :value (val x :label)
                                                     :onChange #(sync! [::d/edit-dim (:ref x) :label (.. % -target -value)])}]))))}
         {:title "ref / 字段" :key "ref"
          :render (fn [_ r] (let [x (rec r)] (ui/el [:div.table-cell [:code (:ref x)] [:span.cell-sub.mono-sm (val x :expr)]])))}
         {:title "类型" :key "type" :width 110
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el (if (= "deprecated" (:status x))
                                       [:span (type-name (val x :type))]
                                       [:> ui/Select {:size "small" :aria-label (str "维度类型 " (:ref x)) :style {:width 96}
                                                      :value (val x :type) :options (opts d/dim-types)
                                                      :onChange #(sync! [::d/edit-dim (:ref x) :type %])}]))))}
         {:title (ui/el [:> ui/Tooltip {:title "为取值建立索引, 问句里直接说“华东”“三甲”也能识别"} "值索引"]) :key "vi" :width 70
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el (when (= "categorical" (val x :type))
                                       [:> ui/Switch {:size "small" :aria-label (str "值索引 " (:ref x))
                                                      :disabled (= "deprecated" (:status x))
                                                      :checked (boolean (val x :value_index))
                                                      :onChange #(sync! [::d/edit-dim (:ref x) :value_index %])}]))))}
         {:title (ui/el [:> ui/Tooltip {:title "对所有人的默认: 脱敏 = 结果显示为 张*、138****5678 且不能按它筛选; 禁止 = 问到就拒绝。可在 “数据权限” 里按角色放开或收紧"} "敏感"])
          :key "sens" :width 96
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el [:> ui/Select {:size "small" :aria-label (str "敏感级别 " (:ref x)) :style {:width 80}
                                                    :disabled (= "deprecated" (:status x))
                                                    :value (or (val x :sensitive) "none")
                                                    :options (opts [["none" "不敏感"] ["mask" "脱敏"] ["deny" "禁止"]])
                                                    :onChange #(sync! [::d/edit-dim (:ref x) :sensitive %])}])))}
         {:title "状态" :key "status" :width 110 :render (fn [_ r] (ui/el [status-badge (rec r)]))}
         {:title "" :key "act" :width 120 :render (fn [_ r] (ui/el [dim-row-actions (rec r)]))}])}]]))

;; ---------------------------------------------------------------- 抽屉: 关系
(defn- new-rel-row [{:keys [new-rel dataset datasets columns]}]
  (let [others (remove #(or (= (:ref %) (:ref dataset)) (= "deprecated" (:status %))) datasets)
        ok? (and (:to new-rel) (not (str/blank? (:from_col new-rel))) (not (str/blank? (:to_col new-rel))))]
    [:div.new-row
     [:> ui/Flex {:gap 8 :wrap true :align "center"}
      [:> ui/Text {} "本表字段"]
      (if (seq (:items columns))
        [:> ui/Select {:aria-label "本表字段" :style {:width 160} :showSearch true :value (:from_col new-rel)
                       :options (clj->js (for [c (:items columns)] {:value (:column_name c) :label (:column_name c)}))
                       :onChange #(sync! [::d/edit-new-rel :from_col %])}]
        [:> ui/Input {:aria-label "本表字段" :style {:width 160} :value (:from_col new-rel)
                      :onChange #(sync! [::d/edit-new-rel :from_col (.. % -target -value)])}])
      [:> ui/Text {} "→"]
      [:> ui/Select {:aria-label "关联数据集" :placeholder "关联数据集" :style {:width 200} :showSearch true
                     :optionFilterProp "label" :value (:to new-rel)
                     :options (clj->js (for [x others] {:value (:ref x) :label (str (:label x) " · " (:ref x))}))
                     :onChange #(sync! [::d/edit-new-rel :to %])}]
      [:> ui/Text {} "."]
      [:> ui/Input {:aria-label "关联字段" :placeholder "字段" :style {:width 130} :value (:to_col new-rel)
                    :onChange #(sync! [::d/edit-new-rel :to_col (.. % -target -value)])}]
      [:> ui/Select {:aria-label "基数" :style {:width 96} :value (or (:cardinality new-rel) "many_to_one")
                     :options (opts d/cardinalities) :onChange #(sync! [::d/edit-new-rel :cardinality %])}]
      [:> ui/Button {:type "primary" :size "small" :disabled (not ok?) :onClick #(rf/dispatch [::d/add-rel])} "添加"]
      [:> ui/Button {:size "small" :type "text" :onClick #(rf/dispatch [::d/new-rel nil])} "取消"]]]))

(defn- rels-card [{:keys [relationships dataset datasets new-rel] :as detail}]
  (let [label-of (into {} (map (juxt :ref :label)) datasets)
        card-name (into {} d/cardinalities)]
    [:> ui/Card {:size "small" :title (str "关系 (" (count (remove #(= "deprecated" (:status %)) relationships)) ")")
                 :extra (when-not new-rel
                          (ui/el [:> ui/Button {:size "small" :icon (ui/i :link)
                                                :onClick #(rf/dispatch [::d/new-rel {:cardinality "many_to_one"}])}
                                  "添加关系"]))}
     (when new-rel [new-rel-row detail])
     (if (empty? relationships)
       [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "没有关系: 这个数据集的指标只能按它自己的维度分析"}]
       [:div.rel-list
        (for [{:keys [ref definition status] :as x} (sort-by #(= "deprecated" (:status %)) relationships)
              :let [{:keys [from to on cardinality]} definition
                    out? (= from (:ref dataset))]]
          ^{:key ref}
          [:div.rel-item {:class (when (= "deprecated" status) "muted")}
           [:> ui/Tag {:color (if out? "blue" "default")} (if out? "引用" "被引用")]
           [:span.rel-text
            [:b (label-of from from)] [:span.mono-sm (str "." (str/join "," (map first on)))]
            " → "
            [:b (label-of to to)] [:span.mono-sm (str "." (str/join "," (map second on)))]]
           [:> ui/Text {:type "secondary"} (card-name cardinality cardinality)]
           [:span.grow]
           [status-badge x]
           (when (not= "deprecated" status)
             [:> ui/Popconfirm {:title "删除这条关系?" :description "发布后, 跨这两个数据集的分析将不可用。"
                                :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                                :onConfirm #(rf/dispatch [::d/deprecate :relationships ref])}
              [:> ui/Button {:size "small" :type "text" :danger true :aria-label (str "删除关系 " ref) :icon (ui/i :delete)}]])])])]))

;; ---------------------------------------------------------------- 抽屉
(defn drawer []
  (let [{:keys [dataset] :as detail} @(rf/subscribe [::d/open-detail])]
    [:> ui/Drawer {:open (some? dataset) :size 920 :destroyOnHidden true
                   :onClose #(rf/dispatch [::d/close])
                   :title (when dataset
                            (ui/el [:> ui/Space {}
                                    [:span (:label dataset)]
                                    [:code (:ref dataset)]
                                    [status-badge dataset]]))
                   :extra (when (and dataset (not= "deprecated" (:status dataset)))
                            (ui/el [:> ui/Popconfirm {:title "废弃这个数据集?"
                                                      :description (if (pos? (:metric_count dataset))
                                                                     (str "有 " (:metric_count dataset) " 个指标基于它, 发布前需要先处理这些指标。")
                                                                     "发布后问数不再使用它。")
                                                      :okText "废弃" :okButtonProps #js {:danger true} :cancelText "取消"
                                                      :onConfirm #(rf/dispatch [::d/deprecate :datasets (:ref dataset)])}
                                    [:> ui/Button {:danger true :icon (ui/i :delete)} "废弃"]]))}
     (when dataset
       [:div.drawer-body
        [:> ui/Descriptions {:size "small" :column 3
                             :items (clj->js [{:key "ds" :label "数据源" :children (get-in dataset [:definition :datasource])}
                                              {:key "src" :label "来源" :children (source-text dataset)}
                                              {:key "m" :label "基于它的指标" :children (str (:metric_count dataset) " 个")}])}]
        (when (and (get-in dataset [:definition :source :table]) (nil? (get-in dataset [:schema_table :id])))
          [:> ui/Alert {:type "info" :showIcon true
                        :title "这个数据源还没有扫描表结构, 字段只能手工输入"
                        :action (ui/el [:> ui/Button {:size "small" :onClick #(rf/dispatch [::ev/navigate :sources {}])} "去数据源"])}])
        [basic-form detail]
        [dims-card detail]
        [rels-card detail]])]))

;; ---------------------------------------------------------------- 关系图
(def issue-color {:error "#E5484D" :warning "#F59E0B"})
(def card-short {"many_to_one" "N:1" "one_to_one" "1:1"})

(defn- g6-data [{:keys [nodes edges]} selected]
  {:nodes (for [{:keys [id label color dims metrics status pending level isolated]} nodes
                :let [dead? (= "deprecated" status)
                      sel? (= selected {:kind :node :id id})]]
            {:id id
             :data {:label label}
             :style {:size #js [136 44] :radius 6
                     :fill (str color "14") :stroke (or (issue-color level) color) :lineWidth (if level 2.5 1.5)
                     :lineDash (when (or dead? pending isolated) #js [5 3]) :opacity (if dead? 0.45 1)
                     :halo sel? :haloStroke color :haloLineWidth 10 :haloStrokeOpacity 0.25
                     :labelText (str label "\n" dims " 维度 · " metrics " 指标" (cond dead? " · 已废弃" pending " · 草稿"))
                     :labelPlacement "center" :labelFontSize 12 :labelLineHeight 17 :labelFill "#1F2329"
                     :labelFontWeight (if sel? 600 400) :cursor "pointer"}})
   :edges (for [{:keys [id source target cardinality status pending level]} edges
                :let [dead? (= "deprecated" status)
                      sel? (= selected {:kind :edge :id id})]]
            {:id id :source source :target target
             :style {:stroke (or (issue-color level) (if sel? "#1F4FD8" "#98A2B3")) :lineWidth (cond sel? 3 level 2 :else 1.4)
                     :lineDash (when (or dead? pending) #js [5 4]) :opacity (if dead? 0.45 1)
                     :endArrow true :endArrowSize 7 :cursor "pointer"
                     :labelText (card-short cardinality cardinality) :labelFontSize 10 :labelFill "#646A73"
                     :labelBackground true :labelBackgroundFill "#fff" :labelBackgroundOpacity 0.9}})})

(def ^:private layout
  {:type "antv-dagre" :rankdir "TB" :nodesep 16 :ranksep 46 :nodeSize #js [136 44]})

(defn- behaviors [graph connect?]
  (clj->js (if connect?
             ["zoom-canvas" {:type "create-edge" :key "create-edge" :trigger "drag"
                             :style {:stroke "#1F4FD8" :lineWidth 2 :lineDash #js [4 4] :endArrow true}
                             :onFinish (fn [^js edge]
                                         ;; 画出的只是临时连线: 去掉它, 在抽屉里确认字段后才真正建关系
                                         (when-let [^js gr @graph] (.removeEdgeData gr #js [(.-id edge)]) (.draw gr))
                                         (rf/dispatch [::d/connect (.-source edge) (.-target edge)]))}]
             ["drag-canvas" "zoom-canvas" "drag-element"])))

(defn- fit! [^js gr]
  (-> (.fitView gr) (.then #(when (> (.getZoom gr) 1) (.zoomTo gr 1 false)))))

(defn rel-canvas
  "G6 画布 (form-3)。结构 (节点/边集合) 变化时重新布局, 只是选中或样式变化时保持位置。"
  [_model _selected _connect?]
  (let [el (atom nil)
        graph (atom nil)
        shape (fn [{:keys [nodes edges]}] [(map :id nodes) (map (juxt :id :source :target) edges)])]
    (r/create-class
     {:display-name "dataset-graph"
      :component-did-mount
      (fn [this]
        (let [[_ model selected connect?] (r/argv this)
              gr (Graph. (clj->js {:container @el :animation false :padding 24
                                   :node {:type "rect"} :edge {:type "cubic-vertical"}
                                   :behaviors (behaviors graph connect?)
                                   :data (g6-data model selected) :layout layout}))]
          (reset! graph gr)
          ;; 端到端测试需要拿到节点坐标来模拟拖拽连线
          (set! (.-__graph ^js @el) gr)
          (.on gr "node:click" #(rf/dispatch [::d/graph-select {:kind :node :id (.. % -target -id)}]))
          (.on gr "node:dblclick" #(rf/dispatch [::d/open (.. % -target -id)]))
          (.on gr "edge:click" #(rf/dispatch [::d/graph-select {:kind :edge :id (.. % -target -id)}]))
          (.on gr "canvas:click" #(rf/dispatch [::d/graph-select nil]))
          (-> (.render gr) (.then #(fit! gr)))))
      :component-did-update
      (fn [this [_ old-model old-selected old-connect?]]
        (let [[_ model selected connect?] (r/argv this)
              ^js gr @graph]
          (when (not= old-connect? connect?) (.setBehaviors gr (behaviors graph connect?)))
          (cond
            (not= (shape old-model) (shape model))
            (do (.setData gr (clj->js (g6-data model selected)))
                (-> (.render gr) (.then #(fit! gr))))
            (or (not= old-model model) (not= old-selected selected))
            ;; 只更新样式, 保留用户拖动后的位置
            (let [{:keys [nodes edges]} (g6-data model selected)]
              (.updateNodeData gr (clj->js (map #(select-keys % [:id :style]) nodes)))
              (.updateEdgeData gr (clj->js (map #(select-keys % [:id :style]) edges)))
              (.draw gr)))))
      :component-will-unmount (fn [_] (some-> @graph .destroy) (reset! graph nil))
      :reagent-render (fn [_ _ connect?] [:div.graph-canvas.rel-canvas {:ref #(reset! el %) :class (when connect? "connecting")}])})))

(defn- issue-list [issues label-of]
  [:div.issue-list
   (for [[i {:keys [level kind ref message]}] (map-indexed vector issues)]
     ^{:key i}
     [:div.issue {:class (name level)
                  :on-click #(when (#{:dataset :relationship} kind)
                               (rf/dispatch [::d/graph-select {:kind (if (= kind :dataset) :node :edge) :id ref}]))}
      [:> ui/Badge {:status (if (= :error level) "error" "warning")}]
      [:span [:b (label-of ref ref)] " " message]])])

(defn- node-detail [{:keys [id]} {:keys [edges nodes]} datasets]
  (let [d (some #(when (= id (:ref %)) %) datasets)
        n (some #(when (= id (:id %)) %) nodes)
        label-of (into {} (map (juxt :ref :label)) datasets)
        out (filter #(= id (:source %)) edges) in (filter #(= id (:target %)) edges)
        {:keys [source datasource primary_key]} (:definition d)]
    [:div.graph-detail
     [:> ui/Flex {:gap 8 :align "center" :wrap true}
      [:> ui/Tag {:color (:color n)} datasource] [:b (:label d)] [status-badge d]]
     [:div [:code id]]
     [:> ui/Descriptions {:size "small" :column 1
                          :items (clj->js [{:key "t" :label "来源" :children (source-text d)}
                                           {:key "k" :label "主键" :children (or (not-empty (str/join ", " primary_key)) "未设置")}
                                           {:key "n" :label "维度 / 指标" :children (str (:dims n) " / " (:metrics n))}])}]
     (for [[title es k] [["引用 (多对一指向)" out :target] ["被引用" in :source]] :when (seq es)]
       ^{:key title}
       [:div.graph-rels
        [:div.graph-rels-title title " · " (count es)]
        (for [e es]
          ^{:key (:id e)}
          [:div.graph-rel
           [:a {:on-click #(rf/dispatch [::d/graph-select {:kind :edge :id (:id e)}])} (label-of (k e) (k e))]
           [:span.mono-sm " " (str/join "," (map first (:on e))) " → " (str/join "," (map second (:on e)))]])])
     (when (and (not= "deprecated" (:status d)) (empty? out) (empty? in))
       [:> ui/Alert {:type "info" :showIcon true :title "孤立的数据集: 基于它的指标只能按它自己的维度分析"}])
     [:> ui/Space {:wrap true}
      [:> ui/Button {:size "small" :type "primary" :icon (ui/i :edit) :onClick #(rf/dispatch [::d/open id])} "编辑"]
      (when (not= "deprecated" (:status d))
        [:> ui/Button {:size "small" :icon (ui/i :link) :onClick #(rf/dispatch [::d/open-with-rel id])} "添加关系"])]]))

(defn- edge-detail [{:keys [id]} {:keys [edges issues]} datasets relationships]
  (let [e (some #(when (= id (:id %)) %) edges)
        r (some #(when (= id (:ref %)) %) relationships)
        label-of (into {} (map (juxt :ref :label)) datasets)
        mine (filter #(= id (:ref %)) issues)]
    (when e
      [:div.graph-detail
       [:> ui/Flex {:gap 8 :align "center" :wrap true}
        [:b (label-of (:source e))] "→" [:b (label-of (:target e))] [status-badge r]]
       [:div [:code id]]
       [:> ui/Descriptions {:size "small" :column 1
                            :items (clj->js [{:key "on" :label "关联字段"
                                              :children (str/join "; " (for [[a b] (:on e)] (str a " = " (d/short-name (:target e)) "." b)))}
                                             {:key "c" :label "基数" :children ((into {} d/cardinalities) (:cardinality e) (:cardinality e))}])}]
       (for [[i x] (map-indexed vector mine)]
         ^{:key i} [:> ui/Alert {:type (if (= :error (:level x)) "error" "warning") :showIcon true :title (:message x)}])
       [:> ui/Space {:wrap true}
        [:> ui/Button {:size "small" :onClick #(rf/dispatch [::d/open (:source e)])} (str "打开 " (label-of (:source e)))]
        (when (not= "deprecated" (:status e))
          [:> ui/Popconfirm {:title "删除这条关系?" :description "发布后, 跨这两个数据集的分析将不可用。"
                             :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                             :onConfirm #(do (rf/dispatch [::d/graph-select nil]) (rf/dispatch [::d/deprecate :relationships id]))}
           [:> ui/Button {:size "small" :danger true :icon (ui/i :delete)} "删除关系"]])]])))

(defn graph-view []
  (let [{:keys [nodes edges issues colors selected connect? validation] :as model} @(rf/subscribe [::d/graph])
        {:keys [data loading?]} @(rf/subscribe [::d/state])
        label-of (into {} (map (juxt :ref :label)) (concat (:datasets data) (:relationships data)))
        rel-label (into {} (for [r (:relationships data) :let [{:keys [from to]} (:definition r)]]
                             [(:ref r) (str (label-of from from) " → " (label-of to to))]))
        errors (count (filter #(= :error (:level %)) issues))]
    [:> ui/Row {:gutter 16 :class "graph-row"}
     [:> ui/Col {:xs 24 :xl 18}
      [:> ui/Flex {:gap 12 :align "center" :wrap true :class "toolbar"}
       [:> ui/Button {:type (if connect? "primary" "default") :icon (ui/i :link) :aria-pressed (boolean connect?)
                      :onClick #(rf/dispatch [::d/connect-mode (not connect?)])}
        (if connect? "连线中: 从数据集拖到它引用的数据集" "连线")]
       (when connect? [:> ui/Button {:type "text" :onClick #(rf/dispatch [::d/connect-mode false])} "退出连线"])
       [:span.grow]
       [:div.graph-legend
        (for [ds (sort (distinct (map :datasource nodes))) :let [c (colors ds)]] ^{:key ds} [:span [:i {:style {:background c}}] ds])
        [:span "虚线: 草稿 / 孤立"] [:span {:style {:color (:error issue-color)}} "红: 错误"] [:span {:style {:color (:warning issue-color)}} "橙: 提醒"]]]
      [:div.graph-wrap
       (when loading? [:div.graph-loading [:> ui/Spin]])
       (if (seq nodes)
         [rel-canvas (select-keys model [:nodes :edges]) selected connect?]
         [:> ui/Blank {:description "还没有数据集"}])]]
     [:> ui/Col {:xs 24 :xl 6}
      [:> ui/Card {:size "small" :title "检查"
                   :class "rel-check"
                   :extra (ui/el [:> ui/Button {:size "small" :loading (boolean (:loading? validation)) :onClick #(rf/dispatch [::d/validate])}
                                  "发布校验"])}
       [:div.issue-sum (str (count (remove #(= "deprecated" (:status %)) nodes)) " 个数据集 · "
                            (count (remove #(= "deprecated" (:status %)) edges)) " 条关系")]
       (cond
         (:error validation) [:> ui/TransientAlert {:type "error" :showIcon true :title (:error validation)}]
         (get-in validation [:result :ok]) [:> ui/TransientAlert {:type "success" :showIcon true :title "发布校验通过 (含编译与 EXPLAIN)"}])
       (if (empty? issues)
         [:> ui/Text {:type "secondary"} "没有发现结构问题。"]
         [:<>
          [:div.issue-sum (if (pos? errors) (str errors " 个错误, ") "") (- (count issues) errors) " 个提醒"]
          [issue-list issues (merge label-of rel-label)]])]
      [:> ui/Card {:size "small" :title "详情" :class "rel-detail"}
       (case (:kind selected)
         :node [node-detail selected model (:datasets data)]
         :edge [edge-detail selected model (:datasets data) (:relationships data)]
         [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank)
                       :description "单击数据集或关系查看, 双击数据集编辑; 打开 “连线” 后从事实表拖到它引用的维表即可新建关系"}])]]]))
