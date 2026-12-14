(ns hongchuang.askdata.views.graph
  "知识图谱浏览 (06 §3.5): AntV G6 5 渲染, 由语义对象自动生成, 只读。
  单击节点看详情, 双击节点以它为中心展开; 用于检查 “业务说法是否都有归宿”。"
  (:require
   ["@antv/g6" :refer [Graph]]
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.graph :as g]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(def kinds
  {"metric" {:name "指标" :color "#1F4FD8" :size 30}
   "dimension" {:name "维度" :color "#2F9E6E" :size 20}
   "dataset" {:name "数据集" :color "#D4860B" :size 36}
   "entity" {:name "业务实体" :color "#0EA5E9" :size 40}
   "action" {:name "业务动作" :color "#E5484D" :size 24}
   "term" {:name "同义词" :color "#8B5CF6" :size 14}})

(def rel-colors {"可按…分析" "#B8C4DC" "同义" "#B7A6F5" "歧义" "#E57373" "值别名" "#B7A6F5"})

(defn- g6-data [{:keys [nodes edges focus]} selected]
  {:nodes (for [{:keys [id kind label]} nodes
                :let [{:keys [color size]} (kinds kind)
                      hot? (or (= id focus) (= id selected))]]
            {:id id
             :data {:kind kind :label label}
             :style {:size (if (= id focus) (+ size 10) size)
                     :fill color :stroke (if hot? "#0F1B33" "#fff") :lineWidth (if hot? 3 1.5)
                     :labelText label :labelPlacement "bottom" :labelFontSize (if (= kind "term") 10 12)
                     :labelFill "#1F2329" :labelFontWeight (if hot? 600 400)
                     :cursor "pointer"}})
   :edges (for [[i {:keys [source target rel analysis]}] (map-indexed vector edges)]
            {:id (str "e" i) :source source :target target
             :data {:rel rel}
             :style {:stroke (rel-colors rel "#C9CDD4") :lineWidth 1.2
                     :lineDash (when (or analysis (= rel "歧义")) #js [4 4])
                     :endArrow true :endArrowSize 6
                     :labelText (when (and focus (not analysis)) rel) :labelFontSize 10 :labelFill "#646A73"
                     :labelBackground true :labelBackgroundFill "#fff" :labelBackgroundOpacity 0.85}})})

(defn- layout [{:keys [focus nodes]}]
  (if focus
    ;; 第一圈的周长按每个节点约 75px 估算, 避免标签互相压住
    {:type "radial" :focusNode focus :unitRadius (max 150 (min 340 (* 12 (count nodes))))
     :preventOverlap true :nodeSize 48 :linkDistance 200}
    {:type "d3-force" :link {:distance 70} :manyBody {:strength -110} :collide {:radius 24}}))

(defn- fit!
  "适配画布, 但不放大到超过 1 倍 (节点少时避免字过大)。"
  [^js gr]
  (-> (.fitView gr)
      (.then #(when (> (.getZoom gr) 1) (.zoomTo gr 1 false)))))

(defn canvas
  "G6 画布 (form-3): 挂载时创建, 数据变化时 setData + 重新布局, 卸载时 destroy。"
  [_data _selected]
  (let [el (atom nil)
        graph (atom nil)
        render! (fn [data selected]
                  (when-let [^js gr @graph]
                    (.setData gr (clj->js (g6-data data selected)))
                    (.setLayout gr (clj->js (layout data)))
                    (-> (.render gr) (.then #(fit! gr)))))]
    (r/create-class
     {:display-name "knowledge-graph"
      :component-did-mount
      (fn [this]
        (let [[_ data selected] (r/argv this)
              gr (Graph. (clj->js {:container @el :animation false
                                   :node {:type "circle"} :edge {:type "line"}
                                   :behaviors ["drag-canvas" "zoom-canvas" "drag-element"]
                                   :data (g6-data data selected)
                                   :layout (layout data)}))]
          (reset! graph gr)
          (.on gr "node:click" #(rf/dispatch [::g/select (.. % -target -id)]))
          (.on gr "node:dblclick" #(rf/dispatch [::g/set :focus (.. % -target -id)]))
          (-> (.render gr) (.then #(fit! gr)))))
      :component-did-update
      (fn [this [_ old-data old-selected]]
        (let [[_ data selected] (r/argv this)]
          (when (or (not= old-data data) (not= old-selected selected))
            (render! data selected))))
      :component-will-unmount (fn [_] (some-> @graph .destroy) (reset! graph nil))
      :reagent-render (fn [_ _] [:div.graph-canvas {:ref #(reset! el %)}])})))

;; ---------------------------------------------------------------- 详情面板
(defn- details [{:keys [nodes edges index]} selected]
  (let [by-id (into {} (map (juxt :id identity)) (concat index nodes))
        n (by-id selected)
        out (filter #(= selected (:source %)) edges)
        in (filter #(= selected (:target %)) edges)
        link (fn [id] [:a {:on-click #(rf/dispatch [::g/select id])} (:label (by-id id) id)])]
    (if-not n
      [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "单击节点查看详情, 双击以它为中心展开"}]
      [:div.graph-detail
       [:> ui/Flex {:gap 8 :align "center"}
        [:> ui/Tag {:color (get-in kinds [(:kind n) :color])} (get-in kinds [(:kind n) :name])]
        [:b (:label n)]]
       [:div [:code (:id n)]]
       (when (:definition n) [:> ui/Paragraph {:type "secondary" :class "graph-def"} (:definition n)])
       [:> ui/Space {:wrap true}
        [:> ui/Button {:size "small" :icon (ui/i :graph) :onClick #(rf/dispatch [::g/set :focus selected])} "以此为中心展开"]
        (when (= "metric" (:kind n))
          [:> ui/Button {:size "small" :onClick #(rf/dispatch [::ev/navigate :metric {:ref selected}])} "打开指标"])]
       (for [[title es k] [["指向" out :target] ["被指向" in :source]]
             :when (seq es)]
         ^{:key title}
         [:div.graph-rels
          [:div.graph-rels-title title " · " (count es)]
          (for [[rel xs] (sort-by key (group-by :rel es))]
            ^{:key rel}
            [:div.graph-rel [:> ui/Text {:type "secondary"} rel] " "
             (interpose "、" (for [x (take 12 xs)] ^{:key (k x)} [link (k x)]))
             (when (> (count xs) 12) (str " 等 " (count xs) " 个"))])])])))

(defn- health-bar [{:keys [counts edges isolated dangling_terms metrics_without_synonyms]}]
  [:> ui/Collapse
   {:size "small" :class "graph-health"
    :items (clj->js
            [{:key "h"
              :label (str (get counts :metric 0) " 个指标 · " (get counts :dimension 0) " 个维度 · "
                          (get counts :dataset 0) " 个数据集 · " (get counts :term 0) " 个同义词 · " edges " 条关系"
                          "  |  悬空同义词 " (count dangling_terms) " · 孤立对象 " (count isolated)
                          " · 没有同义词的指标 " (count metrics_without_synonyms))
              :children
              (ui/el
               [:div.health-body
                (when (seq dangling_terms)
                  [:div [:b "悬空同义词 (目标不存在, 发布会被阻止): "]
                   (for [{:keys [source target]} dangling_terms] ^{:key source} [:> ui/Tag {:color "red"} (subs source 5) " → " target])])
                (when (seq isolated)
                  [:div [:b "孤立对象 (没有任何关系): "]
                   (for [{:keys [id label]} isolated] ^{:key id} [:> ui/Tag {} label])])
                [:div [:b "没有同义词的指标 (用户可能用别的说法提问): "]
                 (if (empty? metrics_without_synonyms)
                   "无"
                   (for [{:keys [id label]} metrics_without_synonyms]
                     ^{:key id} [:> ui/Tag {:class "used-tag" :onClick #(rf/dispatch [::ev/navigate :metric {:ref id}])} label]))]])}])}])

(defn page []
  (let [{:keys [source focus depth terms? loading? data selected error]} @(rf/subscribe [::g/graph])
        index (:index data)]
    [:div.page.graph-page
     [:> ui/Card {:class "graph-explorer"
                  :title (ui/el [:div.graph-heading [:strong "本体图谱"]
                                 [:span "探索业务对象及其关系"]])
                  :extra (ui/el [:> ui/Segmented {:value source :aria-label "数据来源"
                                                  :options (clj->js [{:label "生效版本" :value "release"} {:label "工作区 (含未发布)" :value "workspace"}])
                                                  :onChange #(rf/dispatch [::g/set :source %])}])}
      [:> ui/Flex {:gap 12 :wrap true :align "center" :class "toolbar"}
       [:> ui/Select {:aria-label "聚焦对象" :showSearch {:optionFilterProp "label"} :allowClear true :style {:width 300}
                      :placeholder "搜索指标、维度、数据集或同义词, 以它为中心展开" :value focus
                      :options (clj->js (for [{:keys [id kind label]} (sort-by (juxt :kind :label) index)]
                                          {:value id :label (str (get-in kinds [kind :name]) " · " label)}))
                      :onChange #(rf/dispatch [::g/set :focus %])}]
       (if focus
         [:<>
          [:span.switch-label "展开深度"
           [:> ui/Segmented {:size "small" :value depth :options #js [1 2 3] :onChange #(rf/dispatch [::g/set :depth %])}]]
          [:> ui/Button {:onClick #(rf/dispatch [::g/set :focus nil])} "回到全景"]]
         [:label.switch-label
          [:> ui/Switch {:size "small" :checked terms? :onChange #(rf/dispatch [::g/set :terms? %])}] " 显示同义词"])
       [:> ui/Button {:loading loading? :onClick #(rf/dispatch [::g/load])} "重新查询"]
       (when-let [id (:release_id data)]
         [:> ui/Tag {:color "green"} (str "当前生效 · " (or (:version_label data) id))])
       [:span.grow]
       [:div.graph-legend
        (for [[k {:keys [name color]}] kinds] ^{:key k} [:span [:i {:style {:background color}}] name])
        [:span "虚线: 可按…分析 / 歧义"]]]
      (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])
      (when focus
        (let [relations (filter :ref (:edges data))]
          [:section.graph-live-relations
           [:h4 "业务关系查询结果"]
           (if (seq relations)
             (for [{:keys [ref source target rel cardinality provenance]} relations]
               ^{:key ref}
               [:div [:b rel] "　" [:code source] " → " [:code target] "　" cardinality
                (when (:datasource provenance) [:span (str "　来源 " (:datasource provenance))])])
             [:p "当前展开范围内没有业务关系"])]))
      (when-let [h (:health data)] [health-bar h])
      [:> ui/Row {:gutter 16 :class "graph-row"}
       [:> ui/Col {:xs 24 :xl 17}
        [:div.graph-stage-head
         [:div [:strong (if focus "聚焦关系" "关系全景")]
          [:span "单击查看详情 · 双击聚焦 · 滚轮缩放"]]
         (when data [:div.graph-stage-counts
                     [:span (str (count (:nodes data)) " 个对象")]
                     [:span (str (count (:edges data)) " 条关系")]])]
        [:div.graph-wrap
         (when loading? [:div.graph-loading [:> ui/Spin]])
         (when data [canvas (select-keys data [:nodes :edges :focus]) selected])]]
       [:> ui/Col {:xs 24 :xl 7}
        [:> ui/Card {:size "small" :title "详情" :class "graph-side"}
         [details data selected]]]]]]))
