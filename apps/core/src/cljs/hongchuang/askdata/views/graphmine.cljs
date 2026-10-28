(ns hongchuang.askdata.views.graphmine
  "图关系挖掘页 (智治引擎 M5): Neo4j 实体检索、邻居展开、最短路径、社区发现与只读 Cypher。"
  (:require
   ["@antv/g6" :refer [Graph]]
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.graphmine :as gm]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))
(defn- value [e] (.. e -target -value))

(def palette ["#1F4FD8" "#2F9E6E" "#D4860B" "#8B5CF6" "#E5484D" "#0EA5E9" "#DB2777" "#65A30D" "#7C3AED" "#0891B2"])

(def label-colors
  {"Equipment" "#1F4FD8" "Component" "#2F9E6E" "Batch" "#D4860B" "Process" "#8B5CF6"
   "Device" "#0EA5E9" "Supplier" "#E5484D" "Worker" "#65A30D" "Defect" "#DB2777"})

(def modes
  [{:value "search" :label "实体检索"}
   {:value "path" :label "最短路径"}
   {:value "communities" :label "社区发现"}
   {:value "cypher" :label "只读 Cypher"}])

(defn- comm-color [idx] (get palette (mod (or idx 0) (count palette))))
(defn- label-color [l] (get label-colors l "#8A94A6"))

(defn- degree [edges]
  (frequencies (mapcat (juxt :source :target) edges)))

(defn- g6-data [{:keys [nodes edges]} assignment edge-labels?]
  (let [deg (degree edges)
        show-labels? (<= (count nodes) 180)]
    {:nodes (for [n nodes
                  :let [color (if assignment (comm-color (get assignment (:id n))) (label-color (:label n)))
                        d (get deg (:id n) 0)]]
              {:id (:id n)
               :data {:label (:name n) :kind (:label n)}
               :style {:size (+ 16 (min 14 (* 2 (Math/log (inc d)))))
                       :fill color :stroke "#FFFFFF" :lineWidth 1.5
                       :labelText (when show-labels? (:name n)) :labelPlacement "bottom" :labelFontSize 10
                       :labelFill "#1F2329" :labelBackground true :labelBackgroundFill "#FFFFFF"
                       :labelBackgroundOpacity 0.8 :cursor "pointer"}})
     :edges (for [e edges]
              {:id (:id e) :source (:source e) :target (:target e)
               :data {:type (:type e)}
               :style {:stroke (if edge-labels? "#1F4FD8" "#C9CDD4")
                       :lineWidth (if edge-labels? 2 1)
                       :endArrow (not edge-labels?) :endArrowSize 5
                       :labelText (when edge-labels? (:type e)) :labelFontSize 9 :labelFill "#646A73"
                       :labelBackground true :labelBackgroundFill "#FFFFFF" :labelBackgroundOpacity 0.85}})}))

(defn- layout [data]
  (let [n (count (:nodes data))]
    {:type "d3-force"
     :link {:distance (cond (> n 260) 45 (<= n 4) 200 (<= n 12) 140 (<= n 80) 120 :else 70)}
     :manyBody {:strength (cond (> n 260) -55 (<= n 12) -260 :else -90)}
     :collide {:radius 18}
     :alphaDecay (if (> n 260) 0.08 0.028)
     :preventOverlap true}))

(defn- fit! [^js gr data]
  (let [n (count (:nodes data))
        cap (cond (<= n 12) 1.8 (<= n 80) 1.5 :else 1.0)]
    (-> (.fitView gr)
        (.then (fn [_]
                 (let [z (.getZoom gr)]
                   (when (or (<= n 80) (> z cap)) (.zoomTo gr cap false)))))
        (.catch (fn [_] nil)))))

(defn- refit! [graph ^js gr data]
  (doseq [ms [800 2600]]
    (js/setTimeout (fn [] (when (identical? gr @graph) (fit! gr data))) ms)))

(defn- find-node [data id]
  (some #(when (= id (:id %)) %) (:nodes data)))

(defn canvas
  "G6 画布 (form-3): 挂载时创建; 数据变化时 setData + 重新布局; 卸载时销毁。"
  [data assignment edge-labels? _selected on-select on-expand]
  (let [el (atom nil)
        graph (atom nil)
        data* (atom nil)
        render! (fn [data assignment edge-labels?]
                  (when-let [^js gr @graph]
                    (reset! data* data)
                    (.setData gr (clj->js (g6-data data assignment edge-labels?)))
                    (.setLayout gr (clj->js (layout data)))
                    (-> (.render gr) (.then #(do (fit! gr data) (refit! graph gr data))))))]
    (r/create-class
     {:display-name "graphmine-canvas"
      :component-did-mount
      (fn [this]
        (let [[_ data assignment edge-labels?] (r/argv this)
              gr (Graph. (clj->js {:container @el :animation false
                                   :node {:type "circle"} :edge {:type "line"}
                                   :behaviors ["drag-canvas" "zoom-canvas" "drag-element"]
                                   :data (g6-data data assignment edge-labels?)
                                   :layout (layout data)}))]
          (reset! graph gr)
          (reset! data* data)
          (.on gr "afterlayout" (fn [_] (when (identical? gr @graph) (when-let [d @data*] (fit! gr d)))))
          (.on gr "node:click" #(when-let [n (find-node data (.. % -target -id))] (on-select n)))
          (.on gr "node:dblclick" #(when-let [n (find-node data (.. % -target -id))] (on-expand n)))
          (-> (.render gr) (.then #(do (fit! gr data) (refit! graph gr data))))))
      :component-did-update
      (fn [this [_ old-data old-assignment old-edge-labels]]
        (let [[_ data assignment edge-labels?] (r/argv this)]
          (when (or (not= old-data data) (not= old-assignment assignment) (not= old-edge-labels edge-labels?))
            (render! data assignment edge-labels?))))
      :component-will-unmount (fn [_] (some-> @graph .destroy) (reset! graph nil))
      :reagent-render (fn [_ _ _ _ _ _] [:div.gm-canvas {:ref #(reset! el %)}])})))

;; ---------------------------------------------------------------- 小部件
(defn- props-view [n]
  (when n
    [:div.gm-props
     (for [[k v] (sort-by key (:props n))
           :let [text (cond (nil? v) "—" (and (coll? v) (not (map? v))) (str/join ", " (map str v))
                            (map? v) (str v) :else (str v))]]
       ^{:key (str k)}
       [:div.gm-prop [:span.gm-prop-k (name k)] [:span.gm-prop-v text]])]))

(defn- node-row [n actions]
  [:div.gm-node-row
   [:div.gm-node-main
    [:span.gm-node-dot {:style {:background (label-color (:label n))}}]
    [:div
     [:div.gm-node-name (:name n)]
     [:div.gm-node-meta (:label n) " · " (str/join "/" (:labels n))]]]
   [:div.gm-node-actions actions]])

(defn- label-options [overview]
  (into [{:value "" :label "全部类型"}]
        (map (fn [x] {:value (:label x) :label (str (:label x) " · " (:count x))}))
        (:labels overview)))

(defn- results-panel [s]
  (let [results (:results s)]
    (cond
      (nil? results)
      [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank)
                    :description "输入关键词检索图谱实体, 或直接展开全部类型"}]

      (empty? results)
      [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "没有匹配的实体"}]

      :else
      [:div.gm-results
       (for [n results]
         ^{:key (:id n)}
         [node-row n
          [:> ui/Space {:size 2}
           [:> ui/Button {:size "small" :type "primary" :ghost true
                          :onClick #(rf/dispatch [::gm/expand n 1])} "展开"]
           [:> ui/Button {:size "small" :onClick #(rf/dispatch [::gm/set-endpoint :from n])} "起点"]
           [:> ui/Button {:size "small" :onClick #(rf/dispatch [::gm/set-endpoint :to n])} "终点"]]])])))

(defn- search-box [s]
  [:> ui/Flex {:gap 8 :wrap true}
   [:> ui/Select {:value (:label s) :options (clj->js (label-options (:overview s)))
                  :style {:width 170} :aria-label "节点类型"
                  :onChange #(sync! [::gm/set :label %])}]
   [:> ui/Input.Search {:value (:keyword s) :style {:flex 1} :allowClear true
                        :placeholder "按名称或属性搜索, 如 雷达 / 虚焊"
                        :onChange #(sync! [::gm/set :keyword (value %)])
                        :onSearch #(rf/dispatch [::gm/search]) :enterButton "检索"}]])

(defn- search-panel [s]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [search-box s]
   [:div.gm-results-head
    [:> ui/Text {:type "secondary"}
     (if (:results s)
       (str "检索结果 " (count (:results s)) " 条 · 点击「展开」加载邻居")
       "结果按节点类型排序, 最多返回 30 条")]]
   [results-panel s]])

(defn- endpoint-box [label node side]
  [:div.gm-endpoint
   [:> ui/Text {:type "secondary"} label]
   (if node
     [:> ui/Space {:size 4}
      [:> ui/Tag {:color "blue"} (:name node)]
      [:> ui/Button {:size "small" :type "text"
                     :onClick #(rf/dispatch [::gm/set-endpoint side nil])} "清除"]]
     [:> ui/Text {:type "secondary" :class "gm-endpoint-empty"} "在检索结果中点击按钮选择"])])

(defn- path-panel [s]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [:div.gm-endpoints
    [endpoint-box "起点" (:from s) :from]
    [endpoint-box "终点" (:to s) :to]]
   [:div.gm-inline
    [:> ui/Text {:type "secondary"} "最大深度"]
    [:> ui/InputNumber {:value (:max-depth s) :min 1 :max 10 :style {:width 110}
                        :onChange #(sync! [::gm/set :max-depth %])}]
    [:> ui/Button {:type "primary" :icon (ui/i :search) :loading (= :path (:busy s))
                   :onClick #(rf/dispatch [::gm/shortest-path])} "查找最短路径"]]
   [:> ui/Divider {:plain true :class "gm-slim-divider"}]
   [search-box s]
   [results-panel s]
   (when-let [p (:path s)]
     (if (:found p)
       [:div.gm-path
        [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
         [:> ui/Tag {:color "green"} (str "找到路径 · " (:length p) " 跳")]
         [:> ui/Tag {:color "gray"} "无向"]
         [:> ui/Tag {:color "blue"} (str (count (:nodes p)) " 节点")]]
        [:div.gm-path-chain
         (for [[i n] (map-indexed vector (:nodes p))]
           ^{:key (:id n)}
           [:span.gm-path-node
            [:span.gm-node-dot {:style {:background (label-color (:label n))}}]
            (:name n)
            (when (< i (dec (count (:nodes p)))) [:span.gm-path-arrow "→"])])]]
       [:> ui/Alert {:type "warning" :showIcon true :title "在最大深度内没有找到连通路径"}]))])

(defn- communities-panel [s]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [:> ui/Flex {:gap 8 :wrap true}
    [:> ui/Select {:value (:community-label s) :options (clj->js (label-options (:overview s)))
                   :style {:width 160} :aria-label "社区分析范围"
                   :onChange #(sync! [::gm/set :community-label %])}]
    [:> ui/Text {:type "secondary" :class "gm-inline-label"} "上限"]
    [:> ui/InputNumber {:value (:community-limit s) :min 50 :max 3000 :step 50 :style {:width 100}
                        :onChange #(sync! [::gm/set :community-limit %])}]
    [:> ui/Text {:type "secondary" :class "gm-inline-label"} "最小规模"]
    [:> ui/InputNumber {:value (:min-size s) :min 1 :max 100 :style {:width 90}
                        :onChange #(sync! [::gm/set :min-size %])}]
    [:> ui/Button {:type "primary" :icon (ui/i :graph) :loading (= :communities (:busy s))
                   :onClick #(rf/dispatch [::gm/communities])} "发现社区"]]
   (if-let [c (:communities s)]
     [:div
      [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
       [:> ui/Tag {:color "blue"} (str (count (:communities c)) " 个社区")]
       [:> ui/Tag {} (str "模块度 " (:modularity c))]
       [:> ui/Tag {} (str "耗时 " (:elapsed_ms c) " ms")]]
      [:div.gm-community-list
       (for [cm (:communities c)]
         ^{:key (:id cm)}
         [:div.gm-community
          [:div.gm-community-head
           [:span.gm-node-dot {:style {:background (comm-color (:id cm))}}]
           [:b (str "社区 " (:id cm))]
           [:> ui/Text {:type "secondary"} (str (:size cm) " 节点")]]
          [:div.gm-community-labels
           (for [l (:labels cm)]
             ^{:key (:label l)}
             [:> ui/Tag {} (str (:label l) " · " (:count l))])]
          [:div.gm-community-members
           (for [m (:members cm)]
             ^{:key (:id m)}
             [:span.gm-member (:name m)])]])]]
     [:> ui/Text {:type "secondary"}
      "Louvain 社区发现 (NetworkX): 可限定节点类型与最小社区规模, 结果按社区规模降序排列。"])])

(defn- cypher-table [{:keys [columns rows row_count truncated elapsed_ms]}]
  (when columns
    [:div.gm-cypher
     [:> ui/Space {:wrap true :size 8 :class "gm-result-meta"}
      [:> ui/Tag {:color "blue"} (str (or row_count (count rows)) " 行 · " (or elapsed_ms 0) " ms")]
      (when truncated [:> ui/Tag {:color "orange"} "已截断"])]
     [:> ui/Table
      {:rowKey "__i" :size "small" :scroll #js {:x "max-content"}
       :pagination {:pageSize 12 :hideOnSinglePage true}
       :dataSource (clj->js (map-indexed (fn [i row]
                                           (assoc (zipmap (map #(str "c" %) (range (count columns)))
                                                          (map #(if (nil? %) "∅" (str %)) row))
                                                  "__i" i))
                                         rows))
       :columns (clj->js (map-indexed (fn [i c] {:title (str c) :dataIndex (str "c" i) :key (str "c" i) :ellipsis true})
                                      columns))}]]))

(defn- cypher-panel [s]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [:> ui/TextArea {:rows 7 :class "mono gm-cypher-editor" :value (:cypher s)
                    :onChange #(sync! [::gm/set :cypher (value %)])}]
   [:div.gm-inline
    [:> ui/Button {:type "primary" :icon (ui/i :play) :loading (= :cypher (:busy s))
                   :onClick #(rf/dispatch [::gm/run-cypher])} "执行"]
    [:> ui/Text {:type "secondary"} "只读: 允许 MATCH/WITH/RETURN, 最多返回 200 行"]]
   [cypher-table (:cypher-result s)]])

;; ---------------------------------------------------------------- 概览 / 画布
(defn- source-select [s]
  [:> ui/Select {:value (:source s) :style {:width 220} :loading (:sources-loading? s)
                 :placeholder "选择 Neo4j 数据源"
                 :options (clj->js (map (fn [d] {:value (:code d) :label (str (:name d) " · " (:code d))})
                                        (:datasources s)))
                 :onChange #(rf/dispatch [::gm/select-source %])}])

(defn- overview-bar [s]
  (when-let [o (:overview s)]
    [:div.gm-overview
     [:> ui/Space {:wrap true :size 6}
      [:> ui/Tag {:color "blue"} (str (:nodes o) " 节点")]
      [:> ui/Tag {:color "cyan"} (str (:relationships o) " 关系")]
      (when (:version o)
        [:> ui/Text {:type "secondary" :class "gm-version"} (:version o)])]
     [:div.gm-label-chips
      (for [l (:labels o)]
        ^{:key (:label l)}
        [:span.gm-label-chip
         [:span.gm-node-dot {:style {:background (label-color (:label l))}}]
         (:label l) " " (:count l)])]]))

(defn- legend [s]
  (let [g (:graph s)
        assignment (:assignment s)]
    (if (and assignment (:communities (:communities s)))
      (let [cs (get-in s [:communities :communities])]
        [:> ui/Space {:size 4 :wrap true}
         (for [c (take 8 cs)]
           ^{:key (:id c)}
           [:span.gm-legend-item
            [:span.gm-node-dot {:style {:background (comm-color (:id c))}}]
            (str "社区 " (:id c) " · " (:size c))])
         (when (> (count cs) 8)
           [:span.gm-legend-item (str "+" (- (count cs) 8) " 个社区")])])
      [:> ui/Space {:size 4 :wrap true}
       (for [l (distinct (map :label (:nodes g)))]
         ^{:key l}
         [:span.gm-legend-item
          [:span.gm-node-dot {:style {:background (label-color l)}}]
          l])])))

(defn- writeback-card [s can-edit?]
  "指标5 加分项 5-C1: 把本次挖掘结果登记为动态本体草稿 (仍走草稿→校验→发布)。"
  (when can-edit?
    (let [wb (:writeback s)
          params (:graph-params s)
          mode-names {"neighbors" "邻居展开" "shortest_path" "最短路径" "communities" "社区发现"}]
      [:> ui/Space {:orientation "vertical" :size 8 :style {:width "100%" :marginTop 12}}
       [:> ui/Divider {:plain true :class "gm-slim-divider"}]
       [:> ui/Space {:size 8 :wrap true}
        [:> ui/Button {:icon (ui/i :graph) :loading (= :writeback (:busy s))
                       :disabled (nil? params)
                       :onClick #(rf/dispatch [::gm/writeback-ontology])} "登记为本体草稿"]
        [:> ui/Text {:type "secondary"}
         (if params
           (str "把" (get mode-names (:mode params) "本次") "结果 (数据源 " (:source s) ") 回写为动态本体")
           "先执行一次邻居展开、最短路径或社区发现")]]
       (when wb
         [:<>
          [:> ui/Alert {:type (if (pos? (:count wb)) "success" "info") :showIcon true
                        :title (str "已登记 " (:count wb) " 个本体草稿 · 实体 " (:entities wb)
                                    " / 关系 " (:relationships wb)
                                    " · 本次候选 " (:candidates wb) " 项, 已存在跳过 " (count (:skipped wb)) " 项")
                        :description "重复点击幂等: 本体中已存在的对象只跳过, 不覆盖人工编辑过的定义。"}]
          (when (seq (:created wb))
            [:> ui/Space {:size 4 :wrap true}
             (for [c (take 6 (:created wb))]
               ^{:key (:ref c)}
               [:> ui/Tag {:color (if (= "entity" (:kind c)) "blue" "purple")} (:ref c)])])
          [:> ui/Button {:size "small" :type "link" :icon (ui/i :release)
                         :onClick #(rf/dispatch [::ev/navigate :ontology {}])} "去动态业务本体校验并发布"]])])))

(defn- canvas-card [s can-edit?]
  (let [g (:graph s)]
    [:> ui/Card {:title "关系画布" :class "gm-canvas-card"
                 :extra (ui/el
                         [:> ui/Space {:size 8 :wrap true}
                          [:> ui/Text {:type "secondary"}
                           (str (count (:nodes g)) " 节点 · " (count (:edges g)) " 关系")]
                          (when (seq (:nodes g)) [legend s])])}
     [:div.gm-canvas-wrap
      (if (seq (:nodes g))
        [canvas g (:assignment s) (= "path" (:mode s))
         (:selected s)
         #(rf/dispatch [::gm/select-node %])
         #(rf/dispatch [::gm/expand % 1])]
        [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank)
                      :description "检索实体后点击「展开」, 双击节点继续展开邻居"}])]
     (when-let [n (:selected s)]
       [:div.gm-selected
        [:div.gm-selected-head
         [:span.gm-node-dot {:style {:background (label-color (:label n))}}]
         [:b (:name n)]
         [:> ui/Space {:size 4}
          (for [l (:labels n)] ^{:key l} [:> ui/Tag {:color "blue"} l])]]
        [props-view n]])
     [writeback-card s can-edit?]]))

(defn page []
  (let [s @(rf/subscribe [::gm/state])
        can-edit? @(rf/subscribe [::subs/can? "model.edit"])
        mode-options (if can-edit? modes (remove #(= "cypher" (:value %)) modes))]
    [:div.page.gm-page
     [:div.page-head
      [:h2.page-title "图关系挖掘"]
      [:> ui/Text {:type "secondary"}
       "质量追溯知识图谱: 实体检索、邻居展开、最短路径、社区发现与只读 Cypher"]]
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:xs 24 :xl 9}
       [:> ui/Card {:title "查询" :class "gm-query-card"
                    :extra (ui/el [:> ui/Space {:size 8} [source-select s]])}
        (when (:error s)
          [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title (:error s)}])
        [overview-bar s]
        [:> ui/Segmented {:value (:mode s) :block true :class "gm-modes"
                          :options (clj->js mode-options)
                          :onChange #(rf/dispatch [::gm/set-mode %])}]
        (case (:mode s)
          "path" [path-panel s]
          "communities" [communities-panel s]
          "cypher" [cypher-panel s]
          [search-panel s])]]
      [:> ui/Col {:xs 24 :xl 15}
       [canvas-card s can-edit?]]]]))
