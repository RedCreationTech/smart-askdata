(ns hongchuang.askdata.views.guide
  "跨源向导页面 (智治引擎 M4, 指标4 的 4-A4): 选源 → 选表 → 配关联 → 选字段与聚合 → 生成跨源 SQL → 试算 → 存为逻辑视图。

  整条链路不手写 SQL: 实体映射与关联关系全部用表单项配置, 由后端生成跨源语句。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.guide :as g]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(defn- value [e] (.. e -target -value))

(def agg-options
  [{:value "" :label "无"}
   {:value "count" :label "COUNT"}
   {:value "sum" :label "SUM"}
   {:value "avg" :label "AVG"}
   {:value "min" :label "MIN"}
   {:value "max" :label "MAX"}])

(def op-options
  [{:value "=" :label "等于"}
   {:value "<>" :label "不等于"}
   {:value ">" :label "大于"}
   {:value ">=" :label "大于等于"}
   {:value "<" :label "小于"}
   {:value "<=" :label "小于等于"}
   {:value "like" :label "LIKE"}
   {:value "is null" :label "IS NULL"}
   {:value "is not null" :label "IS NOT NULL"}])

(def join-type-options
  [{:value "inner" :label "INNER JOIN"}
   {:value "left" :label "LEFT JOIN"}
   {:value "right" :label "RIGHT JOIN"}
   {:value "full" :label "FULL JOIN"}])

(defn- selected-cols
  "实体上被勾选的输出字段 (默认全选)。"
  [e]
  (vec (or (:selected e) (map :name (:columns e)))))

(defn- entity-options
  "实体下拉项: 值是实体序号, 与后端 join/filter 的 entity 字段一致。"
  [entities]
  (mapv (fn [i e]
          {:value i :label (str "t" i " · " (:source e) "." (:schema e) "." (:table e))})
        (range) entities))

(defn- column-options [e]
  (mapv (fn [c]
          {:value (:name c)
           :label (str (:name c)
                       (when (:type c) (str " · " (:type c)))
                       (when (:pk c) " · PK"))})
        (:columns e)))

(defn- kind-label
  "图谱投影在向导里的中文标注, 与元数据采集的 table_type 口径一致。"
  [x]
  (get {"node_label" "图谱节点" "relationship" "关系类型"} (:table_type x)))

(defn- source-mode-label [s]
  "结果里每个数据源的取数方式: 关系源直连下推, 图/非直连源抽取到联邦引擎, 并如实报出抽取行数。"
  (let [rows (reduce + 0 (keep :rows (:tables s)))]
    (str (:code s) " · "
         (if (= "attach" (:mode s))
           "直连下推"
           (str (if (= "neo4j" (:type s)) "图谱抽取" "抽取物化")
                (when (pos? rows) (str " " rows " 行")))))))

(defn- result-table [{:keys [columns rows]}]
  [:> ui/Table
   {:rowKey "__i" :size "small" :scroll #js {:x "max-content"} :pagination false
    :dataSource (clj->js
                 (map-indexed
                  (fn [i row]
                    (assoc (zipmap (map #(str "c" %) (range (count columns)))
                                   (map #(if (nil? %) "∅" (str %))
                                        (take (count columns) (concat row (repeat nil)))))
                           "__i" i))
                  rows))
    :columns (clj->js
              (map-indexed
               (fn [i c]
                 {:title (or (:name c) (str c))
                  :dataIndex (str "c" i)
                  :key (str "c" i)
                  :ellipsis true})
               columns))}])

(defn- result-block [result]
  (when result
    [:div.guide-result
     [:> ui/Space {:wrap true :size 8}
      [:> ui/Tag {:color "blue"} (str (:row_count result) " 行 · " (:elapsed_ms result) " ms")]
      (map-indexed (fn [i s]
                     ^{:key i}
                     [:> ui/Tag {} (source-mode-label s)])
                   (:sources result))]
     (when (seq (:warnings result))
       [:<> (map-indexed (fn [i w]
                           ^{:key i}
                           [:> ui/TransientAlert {:type "warning" :showIcon true :class "page-alert" :title w}])
                         (:warnings result))])
     (if (seq (:columns result))
       [result-table result]
       [:> ui/Text {:type "secondary"} "查询成功, 没有返回行。"])]))

;; ---------------------------------------------------------------- 步骤 1: 数据源
(defn- source-step [catalog sources]
  (let [opts (clj->js
              (map (fn [d]
                     {:value (:code d)
                      :label (str (:name d) " · " (:code d) " · " (s/type-label (:type d) (:type d))
                                  (when (empty? (:tables d)) " (未扫描)"))})
                   catalog))]
    [:div.guide-block
     [:> ui/Select {:mode "multiple"
                    :value (clj->js sources)
                    :options opts
                    :style {:width "100%"}
                    :placeholder "选择要整合的数据源 (可跨库种)"
                    :onChange #(sync! [::g/set-sources (vec (js->clj %))])}]
     [:> ui/Space {:wrap true :size 6 :class "guide-tags"}
      (map-indexed
       (fn [i d]
         ^{:key i}
         [:> ui/Tag {:color (if (seq (:tables d)) "blue" "default") :closable false}
          (str (:name d) " · " (s/type-label (:type d) (:type d))
               (when (empty? (:tables d)) " · 未扫描, 请先在数据源页扫描 Schema"))])
       catalog)]]))

;; ---------------------------------------------------------------- 步骤 2: 实体
(defn- toggle-col [e idx col on?]
  (let [sel (selected-cols e)]
    (rf/dispatch [::g/set-columns idx
                  (if on?
                    (conj sel col)
                    (vec (remove #(= col %) sel)))])))

(defn- name-render [_ r]
  (let [c (js->clj r :keywordize-keys true)]
    (ui/el
     [:span
      (when (:pk c) [:> ui/Tag {:color "gold" :class "guide-pk"} "PK"])
      [:span (str " " (:name c))]])))

(defn- type-render [_ r]
  (ui/el [:> ui/Text {:type "secondary"} (:type (js->clj r :keywordize-keys true))]))

(defn- sel-render [e idx]
  (fn [_ r]
    (let [c (js->clj r :keywordize-keys true)
          on? (contains? (set (selected-cols e)) (:name c))]
      (ui/el
       [:> ui/Checkbox {:checked on?
                        :onChange (fn [ev]
                                    (toggle-col e idx (:name c) (.. ev -target -checked)))}]))))

(defn- agg-render [e idx]
  (fn [_ r]
    (let [c (js->clj r :keywordize-keys true)]
      (ui/el
       [:> ui/Select {:size "small"
                      :style {:width "100%"}
                      :value (or (get-in e [:aggs (:name c)]) "")
                      :options (clj->js agg-options)
                      :onChange (fn [v]
                                  (sync! [::g/set-agg idx (:name c)
                                          (when-not (str/blank? (str v)) v)]))}]))))

(defn- entity-card [e idx]
  [:div.guide-entity
   [:> ui/Space {:size 8 :wrap true}
    [:> ui/Tag {:color "geekblue"} (str "t" idx)]
    [:> ui/Text {:strong true} (str (:source e) "." (:schema e) "." (:table e))]
    (when-let [k (kind-label e)] [:> ui/Tag {:color "purple"} k])
    [:> ui/Tag {} (str (count (selected-cols e)) " 个字段")]
    [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                   :onClick #(rf/dispatch [::g/remove-entity idx])} "移除"]]
   [:> ui/Table
    {:rowKey "name" :size "small" :pagination false
     :dataSource (clj->js (:columns e))
     :columns
     (clj->js
      [{:title "字段" :key "name" :width 220 :render name-render}
       {:title "类型" :key "type" :width 140 :render type-render}
       {:title "输出" :key "sel" :width 70 :align "center" :render (sel-render e idx)}
       {:title "聚合" :key "agg" :width 130 :render (agg-render e idx)}])}]])

(defn- table-option [t]
  {:value (:table t)
   :label (str (:schema t) "." (:table t)
               (if-let [k (kind-label t)]
                 (str " · " k)
                 (when (:comment t) (str " · " (:comment t)))))})

(defn- swap-tables [code tables d]
  (let [chosen (set tables)]
    (rf/dispatch [::g/set-source-tables
                  {:source code
                   :tables (vec tables)
                   :meta (mapv (fn [t] {:schema (:schema t) :table (:table t) :id (:id t)
                                        :table_type (:table_type t) :columns (:columns t)})
                               (filter #(contains? chosen (:table %)) (:tables d)))}])))

(defn- pick-tables [d entities]
  (let [code (:code d)]
    [:div.guide-pick
     [:> ui/Space {:size 8}
      [:> ui/Tag {:color "blue"} code]
      [:> ui/Text {:type "secondary"}
       (str (count (:tables d))
            (if (= "neo4j" (:type d)) " 个已扫描的图谱投影 (节点标签/关系类型)" " 张已扫描的表"))]]
     [:> ui/Select {:mode "multiple"
                    :style {:width "100%"}
                    :placeholder (cond
                                   (empty? (:tables d)) "该数据源还没有扫描过 Schema"
                                   (= "neo4j" (:type d)) "选择要整合的图谱投影 (节点标签 / 关系类型)"
                                   :else "选择要整合的表")
                    :disabled (empty? (:tables d))
                    :value (clj->js (mapv :table (filter #(= code (:source %)) entities)))
                    :options (clj->js (map table-option (:tables d)))
                    :onChange (fn [sel] (swap-tables code (js->clj sel) d))}]]))

(defn- entity-step [catalog sources entities]
  [:div.guide-block
   (for [d (filter #(contains? (set sources) (:code %)) catalog)]
     ^{:key (:code d)}
     [pick-tables d entities])
   (when (seq entities)
     [:div.guide-entities
      (map-indexed (fn [i e] ^{:key i} [entity-card e i]) entities)])])

;; ---------------------------------------------------------------- 步骤 3: 关联
(defn- join-row [entities j i]
  [:div.guide-join
   [:> ui/Select {:value (:left_entity j)
                  :options (clj->js (entity-options entities))
                  :style {:width "260px"}
                  :onChange #(sync! [::g/set-join i :left_entity %])}]
   [:> ui/Select {:value (:left_column j)
                  :style {:width "200px"}
                  :options (clj->js (column-options (get entities (:left_entity j))))
                  :onChange #(sync! [::g/set-join i :left_column %])}]
   [:> ui/Text {:strong true} "="]
   [:> ui/Select {:value (:right_entity j)
                  :options (clj->js (entity-options entities))
                  :style {:width "260px"}
                  :onChange #(sync! [::g/set-join i :right_entity %])}]
   [:> ui/Select {:value (:right_column j)
                  :style {:width "200px"}
                  :options (clj->js (column-options (get entities (:right_entity j))))
                  :onChange #(sync! [::g/set-join i :right_column %])}]
   [:> ui/Select {:value (:type j)
                  :options (clj->js join-type-options)
                  :style {:width "150px"}
                  :onChange #(sync! [::g/set-join i :type %])}]
   [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                  :onClick #(rf/dispatch [::g/remove-join i])} "移除"]])

(defn- join-step [entities joins]
  [:div.guide-block
   [:> ui/Button {:icon (ui/i :plus) :onClick #(rf/dispatch [::g/add-join])} "添加关联"]
   (when (seq joins)
     [:div.guide-joins
      (map-indexed (fn [i j] ^{:key i} [join-row entities j i]) joins)])])

;; ---------------------------------------------------------------- 步骤 4: 过滤
(defn- filter-row [entities f i]
  [:div.guide-filter
   [:> ui/Select {:value (:entity f)
                  :options (clj->js (entity-options entities))
                  :style {:width "240px"}
                  :onChange #(sync! [::g/set-filter i :entity %])}]
   [:> ui/Select {:value (:column f)
                  :style {:width "200px"}
                  :options (clj->js (column-options (get entities (:entity f))))
                  :onChange #(sync! [::g/set-filter i :column %])}]
   [:> ui/Select {:value (:op f)
                  :options (clj->js op-options)
                  :style {:width "150px"}
                  :onChange #(sync! [::g/set-filter i :op %])}]
   [:> ui/Input {:value (:value f)
                 :placeholder "值 (生成命名参数, 不拼进 SQL)"
                 :onChange #(sync! [::g/set-filter i :value (value %)])}]
   [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                  :onClick #(rf/dispatch [::g/remove-filter i])} "移除"]])

(defn- filter-step [entities filters]
  [:div.guide-block
   [:> ui/Button {:icon (ui/i :plus) :onClick #(rf/dispatch [::g/add-filter])} "添加过滤条件"]
   (when (seq filters)
     [:div.guide-filters
      (map-indexed (fn [i f] ^{:key i} [filter-row entities f i]) filters)])])

;; ---------------------------------------------------------------- 步骤 5: 生成 / 试算
(defn- generate-card [state]
  [:div.guide-block
   [:> ui/Space {:size 8 :wrap true}
    [:> ui/Segmented {:value (:mode state)
                      :options [{:value "join" :label "关联视图 (JOIN)"}
                                {:value "union" :label "合并视图 (UNION)"}]
                      :onChange #(sync! [::g/set-mode %])}]
    [:> ui/Switch {:checked (boolean (:aggregates? state))
                   :checkedChildren "分组汇总"
                   :unCheckedChildren "明细"
                   :onChange #(sync! [::g/toggle-aggregates])}]
    [:> ui/Button {:type "primary" :icon (ui/i :build) :loading (:busy state)
                   :onClick #(rf/dispatch [::g/generate])} "生成跨源 SQL"]
    [:> ui/Button {:icon (ui/i :play) :loading (:busy state)
                   :onClick #(rf/dispatch [::g/preview])} "试算"]
    [:> ui/Button {:icon (ui/i :undo) :onClick #(rf/dispatch [::g/reset])} "清空重来"]]
   (when (:sql state)
     [:div.guide-sql
      [:> ui/TextArea {:rows 9 :readOnly true :class "mono" :value (:sql state)}]
      (when (seq (:params state))
        [:> ui/Text {:type "secondary"}
         (str "命名参数: "
              (str/join ", " (map (fn [[k v]] (str "$" (name k) "=" v)) (:params state))))])])
   [result-block (:result state)]])

;; ---------------------------------------------------------------- 步骤 6: 保存
(defn- save-card [state]
  (let [{:keys [code name description]} (:save state)]
    [:div.guide-block
     [:div.guide-form
      [:div.guide-field
       [:> ui/Text {:type "secondary"} "视图编码"]
       [:> ui/Input {:value code
                     :placeholder "小写字母开头, 如 cross_qms_erp"
                     :onChange #(sync! [::g/set-save-field :code (value %)])}]]
      [:div.guide-field
       [:> ui/Text {:type "secondary"} "视图名称"]
       [:> ui/Input {:value name
                     :placeholder "如 质量反馈 × 销售"
                     :onChange #(sync! [::g/set-save-field :name (value %)])}]]
      [:div.guide-field
       [:> ui/Text {:type "secondary"} "说明"]
       [:> ui/Input {:value description
                     :placeholder "可选"
                     :onChange #(sync! [::g/set-save-field :description (value %)])}]]]
     [:> ui/Button {:type "primary" :icon (ui/i :save) :loading (:busy state)
                    :onClick #(rf/dispatch [::g/save])} "保存为逻辑视图"]]))

;; ---------------------------------------------------------------- 页面
(defn page []
  (let [state @(rf/subscribe [::g/state])
        catalog (or (:catalog state) [])
        sources (:sources state)
        entities (:entities state)
        can-edit? @(rf/subscribe [::subs/can? "model.edit"])]
    [:div.page
     [:div.page-head
      [:h2.page-title "跨源向导"]
      [:> ui/Text {:type "secondary"} "选源、选表、配关联, 自动生成跨源 SQL 并存成逻辑视图 (全程不手写 SQL)"]]
     [:> ui/Alert {:type "warning" :showIcon true :class "page-alert"
                   :title "联邦 SQL 不受语义层行级/列级策略约束"
                   :description "向导只能选当前角色已授权的数据源; 需要行级隔离的数据请改用问数或数据集。"}]
     (when (:error state)
       [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title (:error state)}])
     [:> ui/Card {:title "① 选择数据源"}
      [source-step catalog sources]]
     [:> ui/Card {:title "② 选择实体 (表)"}
      [entity-step catalog sources entities]]
     [:> ui/Card {:title "③ 配置关联关系"}
      [join-step entities (:joins state)]]
     [:> ui/Card {:title "④ 过滤条件"}
      [filter-step entities (:filters state)]]
     [:> ui/Card {:title "⑤ 生成跨源 SQL"}
      [generate-card state]]
     (when can-edit?
       [:> ui/Card {:title "⑥ 保存为逻辑视图"}
        [save-card state]])]))
