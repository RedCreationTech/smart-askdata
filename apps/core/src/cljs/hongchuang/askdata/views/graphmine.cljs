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
   {:value "patterns" :label "模式回写"}
   {:value "cypher" :label "只读 Cypher"}])

(defn- hex2 [v] (-> v (.toString 16) (.padStart 2 "0")))

(defn- hsl->hex ^string [h s l]
  (let [a (/ (* s (min l (- 100 l))) 100)
        chan (fn [n]
               (let [k (mod (+ n (/ h 30)) 12)
                     v (- l (* a (max -1 (min (- k 3) (- 9 k) 1))))]
                 (Math/round (* v 2.55))))]
    (str "#" (hex2 (chan 0)) (hex2 (chan 8)) (hex2 (chan 4)))))

(defn- comm-color
  "社区配色: 社区数可以超过色板长度, 超出部分用黄金角色相加三档明度生成, 保证任意两个社区不同色。"
  [idx]
  (let [i (max 0 (or idx 0))]
    (or (get palette i)
        (hsl->hex (mod (* i 137.508) 360) 62 (case (mod i 3) 0 46 1 58 68)))))

(defn- label-color [l] (get label-colors l "#8A94A6"))

(defn- degree [edges]
  (frequencies (mapcat (juxt :source :target) edges)))

(defn- g6-data [{:keys [nodes edges]} assignment edge-labels?]
  (let [deg (degree edges)
        show-labels? (<= (count nodes) 180)]
    {:nodes (for [n nodes
                  :let [color (if assignment (if-some [idx (get assignment (:id n))] (comm-color idx) "#ADB5BD") (label-color (:label n)))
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
                       :endArrow true :endArrowSize 5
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
                   (when (> z cap) (.zoomTo gr cap false)))))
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
          (.on gr "node:click" #(when-let [n (find-node @data* (.. % -target -id))] (on-select n)))
          (.on gr "node:dblclick" #(when-let [n (find-node @data* (.. % -target -id))] (on-expand n)))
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
           [:> ui/Button {:size "small" :onClick #(rf/dispatch [::gm/expand n 2])} "展开两跳"]
           [:> ui/Button {:size "small" :onClick #(rf/dispatch [::gm/set-endpoint :from n])} "起点"]
           [:> ui/Button {:size "small" :onClick #(rf/dispatch [::gm/set-endpoint :to n])} "终点"]]])])))

(defn- search-box [s]
  [:> ui/Flex {:gap 8 :wrap true}
   [:> ui/Select {:value (:label s) :options (clj->js (label-options (:overview s)))
                  :style {:width 170} :aria-label "节点类型"
                  :onChange #(sync! [::gm/set :label %])}]
   [:> ui/Input.Search {:value (:keyword s) :style {:flex 1} :allowClear true
                        :placeholder "按名称或属性搜索，例如质检批次"
                        :onChange #(sync! [::gm/set :keyword (value %)])
                        :onSearch #(rf/dispatch [::gm/search]) :enterButton "检索"}]])

(defn- search-panel [s]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [search-box s]
   [:> ui/Select {:aria-label "展开关系类型" :value (or (:rel-type s) "") :style {:minWidth 220}
                  :options (clj->js (into [{:value "" :label "展开全部关系类型"}]
                                      (for [r (get-in s [:overview :relationship_types])]
                                        {:value (:type r) :label (:type r)})))
                  :onChange #(sync! [::gm/set :rel-type %])}]
   [:div.gm-results-head
    [:> ui/Text {:type "secondary"}
     (if (:results s)
       (str "检索结果 " (count (:results s)) " 条 · 点击「展开」加载邻居")
       "结果按节点类型排序, 最多返回 30 条")]]
   [results-panel s]])

(defn- scope-note
  "如实披露本次计算的口径: 全图规模 vs 实际参与计算的节点/边数。"
  [{:keys [graph_nodes graph_relationships scanned_nodes scanned_edges sampled truncated eligible_nodes label_filter]}]
  (when graph_nodes
    [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
     [:> ui/Tag {:color "gray"} (str "全图 " graph_nodes " 节点"
                                     (when graph_relationships (str " / " graph_relationships " 关系")))]
     (when (and (seq label_filter) eligible_nodes)
       [:> ui/Tag {} (str "标签 " label_filter " 命中 " eligible_nodes " 节点")])
     (when scanned_nodes
       [:> ui/Tag {:color (if sampled "orange" "green")}
        (if sampled
          (str "采样子图: 本次参与 " scanned_nodes " 节点"
               (when scanned_edges (str " / " scanned_edges " 边")))
          (str "全量参与 " scanned_nodes " 节点"
               (when scanned_edges (str " / " scanned_edges " 边"))))])
     (when truncated [:> ui/Tag {:color "orange"} "结果已达返回上限"])]))

(defn- all-paths-result [s]
  (when-let [ap (:all-paths s)]
    (if-not (:found ap)
      [:> ui/Alert {:type "warning" :showIcon true
                    :title (or (:message ap) "在最大深度内没有找到连通路径")
                    :description (str "起点 " (:max_depth ap) " 跳内可达 " (:reachable_nodes ap) " 个节点, 全图 "
                                      (:graph_nodes ap) " 个节点; 提高深度上限可扩大搜索范围")}]
      [:div.gm-paths
       [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
        [:> ui/Tag {:color "green"} (str (:path_count ap) " 条简单路径")]
        [:> ui/Tag {} (str "跳数分布 " (str/join " / " (:hop_spread ap)))]
        [:> ui/Tag {:color "gray"} (str "深度上限 " (:max_depth ap) " · 条数上限 " (:max_paths ap))]
        [:> ui/Tag {:color "gray"} (str "可达 " (:reachable_nodes ap) " / 全图 " (:graph_nodes ap) " 节点")]
        (when (:truncated ap) [:> ui/Tag {:color "orange"} "已达上限, 路径可能不止这些"])
        [:> ui/Tag {} (str "耗时 " (:elapsed_ms ap) " ms")]]
       (for [[i p] (map-indexed vector (:paths ap))]
         ^{:key i}
         [:div.gm-path-chain
          [:span.gm-path-node [:b (str "路径 " (inc i) " · " (:length p) " 跳")]]
          (for [[j n] (map-indexed vector (:nodes p))]
            ^{:key (:id n)}
            [:span.gm-path-node
             [:span.gm-node-dot {:style {:background (label-color (:label n))}}]
             (:name n)
             (when (< j (dec (count (:nodes p)))) [:span.gm-path-arrow "→"])])])])))

(defn- writeback-report [{:keys [dry_run discovered selected graph would_create created reused skipped reference_errors]}]
  (let [items (if dry_run would_create created)]
    [:div.gm-writeback
     [:> ui/Alert {:type (if (seq reference_errors) "warning" "success") :showIcon true
                   :title (if dry_run
                            (str "演练清单: 将创建 " (count items) " 个治理草稿 (图谱投影数据集 / 维度 / 实体 / 实体关系)")
                            (str "已写入 " (count items) " 个草稿 · 复用 " (count reused) " · 跳过 " (count skipped)))
                   :description (str "素材口径: 全图 " (:nodes graph) " 节点 / " (:relationships graph) " 关系 · "
                                     "共发现 " discovered " 种关系模式, 本次选用 " selected " 种"
                                     (if dry_run "; 未确认前不会落库。" "; 已按确认写入语义工作区草稿。"))}]
     (when (seq items)
       [:div.gm-wb-list
        (for [i items]
          ^{:key (:ref i)}
          [:div.gm-wb-item [:> ui/Tag {} (:kind i)] (str (:label i) " · " (:ref i))])])
     (when (seq skipped)
       [:div.gm-wb-skipped
        [:> ui/Text {:type "secondary"} (str "未写入 " (count skipped) " 项 (已存在 / 名称无法转成对象 / 结构不合法)")]
        (for [i (take 8 skipped)]
          ^{:key (str (:kind i) ":" (:ref i))}
          [:div.gm-wb-item [:> ui/Tag {:color "orange"} (or (:reason i) "skipped")]
           (str (:kind i) " · " (:ref i) " — " (:message i))])])
     (when (seq reference_errors)
       [:> ui/Alert {:type "warning" :showIcon true :class "gm-wb-errs"
                     :title (str "写入后引用校验新增 " (count reference_errors) " 处问题")
                     :description (str/join "; " (map #(str (:ref %) " " (:message %)) (take 5 reference_errors)))}])
     (when-not dry_run
       [:> ui/Text {:type "secondary"} "草稿已进入语义工作区, 可在「业务本体」页查看血缘, 在「语义模型」页复核后发布。"])]))

(defn- patterns-panel [s can-model?]
  [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
   [:div.gm-inline
    [:> ui/Button {:type "primary" :icon (ui/i :graph) :loading (= :patterns (:busy s))
                   :onClick #(rf/dispatch [::gm/patterns])} "发现关系模式"]
    [:> ui/Text {:type "secondary"} "按 (源标签)-[关系类型]->(目标标签) 聚合全图, 作为本体回写素材"]]
   (when-let [p (:patterns s)]
     [:> ui/Space {:orientation "vertical" :size 10 :style {:width "100%"}}
      (scope-note (assoc p :scanned_nodes nil))
      [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
       [:> ui/Tag {:color "blue"} (str (:pattern_count p) " 种模式")]
       [:> ui/Tag {} (str "耗时 " (:elapsed_ms p) " ms")]
       (when (:truncated p) [:> ui/Tag {:color "orange"} "模式数已达上限, 可能存在未列出的模式"])]
      [:> ui/Table {:rowKey "k" :size "small" :scroll #js {:x "max-content"}
                    :pagination {:pageSize 8 :hideOnSinglePage true}
                    :dataSource (clj->js (map-indexed (fn [i x] (assoc x "k" i)) (:patterns p)))
                    :columns (clj->js [{:title "源标签" :dataIndex "from_label" :width 110}
                                 {:title "关系类型" :dataIndex "rel_type" :width 140}
                                 {:title "目标标签" :dataIndex "to_label" :width 110}
                                 {:title "边数" :dataIndex "count" :width 70}
                                 {:title "基数" :dataIndex "cardinality" :width 120}
                                 {:title "推断依据" :dataIndex "cardinality_reason" :ellipsis true}])}]
      (if-not can-model?
        [:> ui/Text {:type "secondary"} "回写本体需要「模型编辑」权限, 当前账号只能查看挖掘结果。"]
        [:div.gm-inline
         [:> ui/Button {:loading (= :writeback (:busy s))
                        :onClick #(rf/dispatch [::gm/writeback false])} "预览回写清单"]
         (when-let [w (:writeback s)]
           [:> ui/Button {:type "primary" :loading (= :writeback (:busy s))
                          :disabled (zero? (count (:would_create w)))
                          :onClick #(rf/dispatch [::gm/writeback true])}
            (str "确认写入 " (count (:would_create w)) " 个草稿")])])
      (when-let [w (or (:writeback s) (:writeback-result s))]
        [writeback-report w])
     ])
   (when-not (:patterns s)
     [:> ui/Text {:type "secondary"}
      "关系模式发现会统计每种 (标签)-[关系]->(标签) 的边数与端点真实度数, 据此推断基数约束; 预览不落库, 确认后才写入语义工作区草稿。"])])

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
   [:> ui/Segmented {:value (:path-mode s) :block true
                     :options (clj->js [{:value "shortest" :label "最短路径"}
                                        {:value "all" :label "全部简单路径"}])
                     :onChange #(sync! [::gm/set :path-mode %])}]
   [:div.gm-inline
    [:> ui/Text {:type "secondary"} "最大深度"]
    [:> ui/InputNumber {:value (:max-depth s) :min 1 :max (if (= "all" (:path-mode s)) 8 10)
                        :style {:width 110}
                        :onChange #(sync! [::gm/set :max-depth %])}]
    (when (= "all" (:path-mode s))
      [:<>
       [:> ui/Text {:type "secondary"} "条数上限"]
       [:> ui/InputNumber {:value (:max-paths s) :min 1 :max 200 :style {:width 110}
                           :onChange #(sync! [::gm/set :max-paths %])}]])
    (if (= "all" (:path-mode s))
      [:> ui/Button {:type "primary" :icon (ui/i :search) :loading (= :all-paths (:busy s))
                     :onClick #(rf/dispatch [::gm/all-paths])} "枚举全部路径"]
      [:> ui/Button {:type "primary" :icon (ui/i :search) :loading (= :path (:busy s))
                     :onClick #(rf/dispatch [::gm/shortest-path])} "查找最短路径"])]
   [:> ui/Divider {:plain true :class "gm-slim-divider"}]
   [search-box s]
   [results-panel s]
   [all-paths-result s]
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
            (when-let [edge (nth (:edges p) i nil)]
              [:span.gm-path-arrow (if (= (:id n) (:source edge))
                                     (str " ─" (:type edge) "→ ")
                                     (str " ←" (:type edge) "─ "))])])]]
       [:> ui/Alert {:type "warning" :showIcon true
                     :title (or (:message p) "在最大深度内没有找到连通路径")
                     :description (str "按无向边搜索, 深度上限 " (:max-depth s) " 跳; 全图 "
                                       (:graph_nodes p) " 个节点")}]))])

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
      (scope-note c)
      (when-not (empty? (:label_filter c))
        [:> ui/Text {:type "secondary"}
         (str "分析范围限定节点标签 " (:label_filter c) ", 提高「上限」可扩大参与计算的规模")])
      [:> ui/Space {:wrap true :size 6 :class "gm-result-meta"}
       [:> ui/Tag {:color "blue"} (str (count (:communities c)) " 个社区")]
       [:> ui/Tag {} (str "Louvain · 随机种子 " (:seed c))]
       [:> ui/Tag {} (str "参与计算子图的模块度 " (:modularity c))]
       (when (pos? (or (:excluded_nodes c) 0)) [:> ui/Tag {} (str (:excluded_nodes c) " 个节点低于最小社区规模")])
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
    (let [wb (:ontology-writeback s)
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
          [:> ui/Text {:type "secondary"}
           (str "实体 " (:entities wb) " / 关系 " (:relationships wb)
                " · 本次候选 " (:candidates wb) " 项, 已存在跳过 " (count (:skipped wb)) " 项") ]
          (when (seq (:created wb))
            [:> ui/Space {:size 4 :wrap true}
             (for [c (take 6 (:created wb))]
               ^{:key (:ref c)}
               [:> ui/Tag {:color (if (= "entity" (:kind c)) "blue" "purple")} (:ref c)])])
          [:> ui/Button {:size "small" :type "link" :icon (ui/i :release)
                         :onClick #(rf/dispatch [::ev/navigate :ontology {}])} "去动态业务本体校验并发布"]])])))

(defn- canvas-card [s can-edit?]
  (let [g (:graph s)
        sc (:scope g)]
    [:> ui/Card {:title "关系画布" :class "gm-canvas-card"
                 :extra (ui/el
                         [:> ui/Text {:type "secondary"}
                          (str (count (:nodes g)) " 节点 · " (count (:edges g)) " 关系")])}
     (when (seq (:nodes g))
       [:div.gm-canvas-head
        (scope-note sc)
        (when-let [d (:depth sc)] [:> ui/Tag {:color "blue"} (str "展开深度 " d " 跳")])
        (when-let [rt (not-empty (:rel_type sc))] [:> ui/Tag {} rt])
        (when-let [lf (not-empty (:label_filter sc))] [:> ui/Tag {:color "blue"} (str "限定标签 " lf)])
        (when (:sampled sc)
          [:> ui/Text {:type "secondary"} "画布只呈现本次查询命中的子图, 不是全图快照"])])
     ;; 图例单独占一行: 放在卡片 extra 里会把「关系画布」标题挤成省略号
     (when (seq (:nodes g))
       [:div.gm-legend [legend s]])
     (when (:initial-preview? s)
       [:p.gm-preview-note "默认展示首个实体的一跳关系；可检索其他实体继续探索。"])
     [:div.gm-canvas-wrap
      (cond
        (:initial-loading? s) [:div.gm-initial-loading [:> ui/Spin] [:span "正在加载图谱预览…"]]
        (seq (:nodes g)) [canvas g (:assignment s) (= "path" (:mode s))
                          (:selected s)
                          #(rf/dispatch [::gm/select-node %])
                          #(rf/dispatch [::gm/expand % 1])]
        :else [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank)
                           :description (cond
                                          (:error s) "图谱加载失败，请检查数据源后重试"
                                          (:initial-empty? s) "当前数据源没有可展示的实体"
                                          :else "检索实体后点击「展开」，双击节点继续展开邻居")}])]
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
       "质量追溯知识图谱: 实体检索、邻居展开、最短路径与全部简单路径、社区发现、关系模式回写与只读 Cypher"]]
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:xs 24 :xl 9}
       [:> ui/Card {:title "查询" :class "gm-query-card"
                    :extra (ui/el [:> ui/Space {:size 8} [source-select s]])}
        (when (:error s)
          [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title (:error s)}])
        [overview-bar s]
        [:> ui/Segmented {:value (:mode s) :block true :class "gm-modes"
                          :options (clj->js mode-options)
                          :onChange #(rf/dispatch [::gm/set-mode %])}]
        (case (:mode s)
          "path" [path-panel s]
          "communities" [communities-panel s]
          "patterns" [patterns-panel s can-edit?]
          "cypher" [cypher-panel s]
          [search-panel s])]]
      [:> ui/Col {:xs 24 :xl 15}
       [canvas-card s can-edit?]]]]))
