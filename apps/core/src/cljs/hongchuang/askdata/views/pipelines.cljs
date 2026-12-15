(ns hongchuang.askdata.views.pipelines
  "拖拽编排与数据 API 页 (智治引擎 M6, 指标6)。

  左侧编排列表, 中间 DAG 画布 (指针拖拽 / 端口连线), 右侧节点配置;
  顶部工具条保存 / 试算 / 发布, 「数据 API」页签管理已发布接口与令牌。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.pipelines :as p]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.views.lineage :as lineage]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))
(defn- value [e] (.. e -target -value))
(defn- v [x] (if (nil? x) "" (str x)))

(defn- copy! [text]
  (try
    (-> (.. js/navigator -clipboard (writeText text))
        (.then (fn [_] (ui/toast! "已复制到剪贴板")))
        (.catch (fn [_] (ui/toast! :error "复制失败, 请手动选择文本"))))
    (catch :default _
      (ui/toast! :error "当前环境不支持剪贴板, 请手动复制"))))

(defn- api-url [slug]
  (str (.. js/window -location -origin) "/api/open/v1/" slug))

;; ---------------------------------------------------------------- 画布几何
(def ^:private node-w 168)
(def ^:private out-y 26)
(defonce ^:private zoom (r/atom 0.7))
(defonce ^:private viewport-el (atom nil))
(defonce ^:private fit-sig (atom nil))

(defn- in-y [handle] (if (= "right" handle) 52 24))

(defn- plane-size [g]
  (let [nodes (:nodes g)
        w (if (seq nodes) (+ 240 (apply max (map :x nodes))) 1400)
        h (if (seq nodes) (+ 150 (apply max (map :y nodes))) 540)]
    [(max 1200.0 (double w)) (max 540.0 (double h))]))

(defn- out-pt [n] [(+ (:x n) node-w) (+ (:y n) out-y)])

(defn- in-pt [n handle] [(:x n) (+ (:y n) (in-y handle))])

(defn- edge-path [[sx sy] [tx ty]]
  (let [dx (max 40 (* 0.4 (Math/abs (- tx sx))))]
    (str "M " sx " " sy " C " (+ sx dx) " " sy ", " (- tx dx) " " ty ", " tx " " ty)))

(defn- fit-zoom! [pw ph]
  (when-let [el @viewport-el]
    (let [w (.-clientWidth el) h (.-clientHeight el)
          z (min 1.0 (max 0.3 (min (/ (- w 32) pw) (/ (- h 32) ph))))]
      (reset! zoom z))))

(defn- start-drag! [e n]
  (.stopPropagation e)
  (let [el (.-currentTarget e)
        ox (.-clientX e) oy (.-clientY e)
        x0 (:x n) y0 (:y n)
        z @zoom]
    (letfn [(move [ev]
              (rf/dispatch [::p/move-node (:id n)
                            (+ x0 (/ (- (.-clientX ev) ox) z))
                            (+ y0 (/ (- (.-clientY ev) oy) z))]))
            (up [_]
              (.removeEventListener el "pointermove" move)
              (.removeEventListener el "pointerup" up)
              (.removeEventListener el "pointercancel" up))]
      (try (.setPointerCapture el (.-pointerId e)) (catch :default _ nil))
      (.addEventListener el "pointermove" move)
      (.addEventListener el "pointerup" up)
      (.addEventListener el "pointercancel" up))))

;; ---------------------------------------------------------------- 节点
(defn- summary [n]
  (let [{:keys [datasource schema_name table condition columns expressions keys order_by how left_key right_key
                group_by by limit params]} (:config n)]
    (case (:type n)
      "source" (str (or datasource "—") " · "
                    (when-not (str/blank? (v schema_name)) (str schema_name "."))
                    (or table "未选表"))
      "filter" (str "WHERE " (or condition ""))
      "quality" (str "仅保留: " (or condition ""))
      "select" (str (count (remove str/blank? (str/split-lines (v columns)))) " 个输出列")
      "derive" (str (count (remove str/blank? (str/split-lines (v expressions)))) " 个派生字段")
      "deduplicate" (str "按 " (v keys) " 去重 · " (v order_by))
      "join" (str (str/upper-case (v how)) " · " (v left_key) " = " (v right_key))
      "aggregate" (str "按 " (if (str/blank? (v group_by)) "—"
                           (str/replace (v group_by) #"\n" ", "))
                       " 汇总")
      "sort" (str (str/replace (v by) #"\n" ", ")
                  (when limit (str " · 上限 " limit)))
      "output" (str (count params) " 个参数 · 只读接口输出")
      "")))

(defn- node-card [n selected? connecting-id can-edit?]
  (let [t (:type n)
        ports (if (= "join" t) [["left" 24] ["right" 52]] [[nil 24]])]
    [:div.pl-node
     {:class (str/join " " (cond-> [(str "pl-node-" t)]
                             selected? (conj "selected")
                             (= (:id n) connecting-id) (conj "connecting")))
      :style {:left (:x n) :top (:y n) :borderTopColor (get p/node-colors t)}
      :onClick (fn [e] (.stopPropagation e) (rf/dispatch [::p/select-node (:id n)]))
      :onPointerDown (when can-edit? #(start-drag! % n))}
     (for [[handle y] ports]
       ^{:key (str "in" handle)}
       [:span.pl-port.pl-port-in
        {:class (str (when (= "join" t) (str "pl-port-" handle))
                     (when (= (:id n) connecting-id) " pl-port-ready"))
         :style {:top (- y 7)}
         :title (if (= "join" t) (if (= handle "left") "左输入" "右输入") "输入端口")
         :onPointerDown #(.stopPropagation %)
         :onClick (fn [e]
                    (.stopPropagation e)
                    (when (and connecting-id (not= connecting-id (:id n)))
                      (rf/dispatch [::p/connect {:source connecting-id :target (:id n)
                                                 :handle handle}])))}])
     [:div.pl-node-head
      [:span.pl-node-dot {:style {:background (get p/node-colors t)}}]
      [:span.pl-node-type (get p/node-labels t)]
      (when can-edit?
        [:button.pl-node-del
         {:aria-label "删除节点" :title "删除节点"
          :onPointerDown #(.stopPropagation %)
          :onClick (fn [e] (.stopPropagation e) (rf/dispatch [::p/delete-node (:id n)]))} "×"])]
     [:div.pl-node-body (summary n)]
     (when-not (= "output" t)
       [:span.pl-port.pl-port-out
        {:style {:top (- out-y 7)}
         :title "点击后选择下游节点的输入端口"
         :onPointerDown #(.stopPropagation %)
         :onClick (fn [e]
                    (.stopPropagation e)
                    (when can-edit? (rf/dispatch [::p/start-connect (:id n)])))}])]))

;; ---------------------------------------------------------------- 画布
(defn- palette [can-edit?]
  (when can-edit?
    [:div.pl-palette
     [:span.pl-palette-label "拖入画布"]
     (for [t p/node-types]
       ^{:key t}
       [:div.pl-palette-item
        {:draggable true
         :title (str "拖动到画布, 或点击添加「" (get p/node-labels t) "」节点")
         :onDragStart (fn [e]
                        (.. e -dataTransfer (setData "text/plain" t))
                        (set! (.. e -dataTransfer -effectAllowed) "copy"))
         :onClick #(rf/dispatch [::p/add-node t nil])}
        [:span.pl-node-dot {:style {:background (get p/node-colors t)}}]
        (get p/node-labels t)])]))

(defn- drop-node! [e]
  (.preventDefault e)
  (let [t (.. e -dataTransfer (getData "text/plain"))
        rect (.. e -currentTarget getBoundingClientRect)
        x (/ (- (.-clientX e) (.-left rect)) @zoom)
        y (/ (- (.-clientY e) (.-top rect)) @zoom)]
    (when (some #{t} p/node-types)
      (rf/dispatch [::p/add-node t {:x x :y y}]))))

(defn- canvas [g selected-id connecting-id can-edit?]
  (let [[pw ph] (plane-size g)
        z @zoom
        sig (str/join "," (map :id (:nodes g)))
        by-id (into {} (map (juxt :id identity)) (:nodes g))
        clear! (fn [_]
                 (rf/dispatch [::p/select-node nil])
                 (rf/dispatch [::p/cancel-connect]))]
    (when (not= sig @fit-sig)
      (reset! fit-sig sig)
      (js/setTimeout #(fit-zoom! pw ph) 40))
    [:div.pl-canvas
     [:div.pl-zoom
      [:> ui/Button {:size "small" :type "text" :title "缩小"
                     :onClick #(swap! zoom (fn [x] (max 0.3 (- x 0.1))))} "−"]
      [:span.pl-zoom-label (str (Math/round (* 100 z)) "%")]
      [:> ui/Button {:size "small" :type "text" :title "放大"
                     :onClick #(swap! zoom (fn [x] (min 1.2 (+ x 0.1))))} "+"]
      [:> ui/Button {:size "small" :type "text" :title "适应画布"
                     :onClick #(fit-zoom! pw ph)} "适应"]]
     [:div.pl-viewport {:ref #(reset! viewport-el %)}
      [:div.pl-sizer {:style {:width (* pw z) :height (* ph z)}}
       [:div.pl-plane
        {:style {:width pw :height ph :transform (str "scale(" z ")")}
         :onClick clear!
         :onDragOver #(.preventDefault %)
         :onDrop drop-node!}
        [:svg.pl-edges {:width pw :height ph}
         (for [e (:edges g)
               :let [s (by-id (:source e))
                     t (by-id (:target e))]
               :when (and s t)]
           (let [d (edge-path (out-pt s) (in-pt t (:target_handle e)))]
             ^{:key (:id e)}
             [:g
              [:path.pl-edge-hit {:d d
                                  :onClick (fn [ev]
                                             (.stopPropagation ev)
                                             (when can-edit?
                                               (rf/dispatch [::p/disconnect (:id e)])
                                               (ui/toast! "已断开连线")))}]
              [:path.pl-edge {:d d}]]))]
        (for [n (:nodes g)]
          ^{:key (:id n)}
          [node-card n (= (:id n) selected-id) connecting-id can-edit?])]]]
     [:div.pl-canvas-foot
      (if connecting-id
        [:span.pl-connecting "连线中: 点击下游节点左侧圆点完成连接, 点击空白处取消"]
        [:span "拖动节点移动 · 从右侧圆点拉线到下游 · 点击连线断开"])]]))

;; ---------------------------------------------------------------- 侧栏 / 工具条
(defn- pipeline-list [s can-edit?]
  (let [items (:list s)
        cur (get-in s [:draft :id])]
    [:div.pl-side
     [:div.pl-side-head
      [:div.pl-side-title (str "编排 " (count (or items [])))]
      (when can-edit?
        [:> ui/Space {:size 4}
         [:> ui/Button {:size "small" :type "primary" :ghost true :icon (ui/i :plus)
                        :onClick #(rf/dispatch [::p/new])} "新建"]
         [:> ui/Button {:size "small" :icon (ui/i :bulb) :title "生成一张可运行的 ERP 示例编排"
                        :onClick #(rf/dispatch [::p/sample])} "示例"]])]
     [:div.pl-side-body
      (if (empty? items)
        [:div.pl-side-empty "暂无编排。点击「示例」生成一张 ERP 品类销售额的跨表编排。"]
        (for [it items]
          ^{:key (:id it)}
          [:div.pl-side-item
           {:class (when (= cur (:id it)) "active")
            :onClick #(rf/dispatch [::p/open (:id it)])}
           [:div.pl-side-name (:name it)]
           [:div.pl-side-meta [:code (v (:code it))]]
           [:div.pl-side-meta
            (str "rev " (:revision it) " · " (or (fmt/datetime (:updated_at it)) "—"))]
           (when (seq (:sources it))
             [:div.pl-side-tags
              (for [c (:sources it)]
                ^{:key c} [:> ui/Tag {:color "blue"} c])])]))]]))

(defn- toolbar [s can-edit?]
  (let [d (:draft s)
        editing? (boolean (:id d))]
    [:div.pl-toolbar
     [:> ui/Input {:value (v (:name d)) :placeholder "编排名称" :class "pl-name"
                   :disabled (not can-edit?)
                   :onChange #(sync! [::p/set-draft :name (value %)])}]
     [:> ui/Input {:value (v (:code d)) :placeholder "编码 (小写字母开头)" :class "mono pl-code"
                   :disabled (or (not can-edit?) editing?)
                   :title (when editing? "编码创建后不可修改")
                   :onChange #(sync! [::p/set-draft :code (value %)])}]
     [:> ui/Select {:value (or (:status d) "draft") :class "pl-status"
                    :options (clj->js [{:value "draft" :label "草稿"}
                                       {:value "active" :label "启用"}
                                       {:value "disabled" :label "停用"}])
                    :disabled (not can-edit?)
                    :onChange #(sync! [::p/set-draft :status %])}]
     [:span.grow]
     (if can-edit?
       [:> ui/Space {:size 8 :wrap true}
        [:> ui/Button {:icon (ui/i :save) :loading (= :save (:busy s))
                       :onClick #(rf/dispatch [::p/save])} "保存"]
        [:> ui/Button {:icon (ui/i :play)
                       :onClick #(rf/dispatch [::p/open-preview])} "试算"]
        (when editing?
          [:> ui/Button {:icon (ui/i :play) :onClick #(rf/dispatch [::p/open-preview :saved])} "运行已存版本"])
        (when editing?
          [:> ui/Button {:icon (ui/i :history)
                         :onClick #(rf/dispatch [::p/open-schedule])}
           (if (get-in s [:schedule :enabled]) "调度已启用" "定时调度")])
        [:> ui/Button {:type "primary" :icon (ui/i :rocket)
                       :loading (= :publish (:busy s))
                       :onClick #(rf/dispatch [::p/open-publish])} "发布 API"]
        [:> ui/Popconfirm {:title "删除该编排? 已发布的数据 API 会同时失效" :okText "删除" :cancelText "取消"
                           :onConfirm #(rf/dispatch [::p/delete (:id d)])}
         [:> ui/Button {:danger true :icon (ui/i :delete)} "删除"]]]
       (when editing?
         [:> ui/Button {:icon (ui/i :play) :onClick #(rf/dispatch [::p/open-preview :saved])} "运行已存版本"]))]))

;; ---------------------------------------------------------------- 右侧配置
(defn- field [label control]
  [:div.pl-field
   [:span.pl-field-label label]
   control])

(defn- with-current [opts value*]
  (if (and (not (str/blank? (v value*)))
           (not-any? #(= value* (:value %)) opts))
    (conj opts {:value value* :label value*})
    opts))

(defn- source-config [s n can-edit?]
  (let [c (:config n)
        code (:datasource c)
        ds-opts (mapv (fn [d] {:value (:code d) :label (str (:name d) " · " (:code d))})
                      (:datasources s))
        tables (get-in s [:tables code])
        t-opts (mapv (fn [t] {:value (:table_name t)
                              :label (str (:schema_name t) "." (:table_name t))})
                     tables)]
    [:div.pl-fields
     [field "数据源"
      [:> ui/Select {:value (when-not (str/blank? (v code)) code)
                     :options (clj->js (with-current ds-opts code))
                     :placeholder "选择数据源"
                     :showSearch true
                     :disabled (not can-edit?)
                     :style {:width "100%"}
                     :onChange #(do (sync! [::p/update-config (:id n) :datasource %])
                                    (rf/dispatch [::p/load-tables %]))}]]
     [field "Schema"
      [:> ui/Input {:value (v (:schema_name c)) :placeholder "public / dbo / SYSDBA"
                    :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :schema_name (value %)])}]]
     [field "表名"
      [:> ui/Input {:value (v (:table c)) :placeholder "表名, 如 sales_order"
                    :class "mono" :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :table (value %)])}]]
     (when (seq t-opts)
       [field "从已扫描表中选择"
        [:> ui/Select {:value nil :placeholder (str (count t-opts) " 张表可用")
                       :showSearch true :optionFilterProp "label"
                       :options (clj->js t-opts)
                       :disabled (not can-edit?)
                       :style {:width "100%"}
                       :onChange (fn [tv]
                                   (when-let [t (some #(when (= tv (:table_name %)) %) tables)]
                                     (sync! [::p/update-config (:id n) :table (:table_name t)])
                                     (sync! [::p/update-config (:id n) :schema_name (:schema_name t)])))}]])]))

(defn- filter-config [n can-edit?]
  [field "条件 (SQL WHERE)"
   [:> ui/TextArea {:rows 4 :class "mono" :value (v (get-in n [:config :condition]))
                    :placeholder "amount >= :min_amount AND status = 'completed'"
                    :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :condition (value %)])}]])

(defn- select-config [n can-edit?]
  [field "输出列 (每行 expr AS 别名)"
   [:> ui/TextArea {:rows 6 :class "mono" :value (v (get-in n [:config :columns]))
                    :placeholder "order_id AS 订单号\namount AS 金额"
                    :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :columns (value %)])}]])

(defn- derive-config [n can-edit?]
  [field "派生字段 (每行 表达式 AS 别名)"
   [:> ui/TextArea {:rows 6 :class "mono" :value (v (get-in n [:config :expressions]))
                    :placeholder "price * quantity AS amount\nupper(code) AS normalized_code"
                    :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :expressions (value %)])}]])

(defn- deduplicate-config [n can-edit?]
  [:div.pl-fields
   [field "去重键 (每行一个)"
    [:> ui/TextArea {:rows 3 :class "mono" :value (v (get-in n [:config :keys]))
                     :placeholder "person_id" :disabled (not can-edit?)
                     :onChange #(sync! [::p/update-config (:id n) :keys (value %)])}]]
   [field "保留顺序"
    [:> ui/TextArea {:rows 3 :class "mono" :value (v (get-in n [:config :order_by]))
                     :placeholder "updated_at DESC" :disabled (not can-edit?)
                     :onChange #(sync! [::p/update-config (:id n) :order_by (value %)])}]]])

(defn- join-config [n can-edit?]
  (let [c (:config n)]
    [:div.pl-fields
     [field "关联方式"
      [:> ui/Select {:value (or (:how c) "inner") :style {:width "100%"}
                     :options (clj->js [{:value "inner" :label "INNER JOIN"}
                                        {:value "left" :label "LEFT JOIN"}
                                        {:value "right" :label "RIGHT JOIN"}])
                     :disabled (not can-edit?)
                     :onChange #(sync! [::p/update-config (:id n) :how %])}]]
     [field "左输入关联键 (L 口)"
      [:> ui/Input {:value (v (:left_key c)) :class "mono" :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :left_key (value %)])}]]
     [field "右输入关联键 (R 口)"
      [:> ui/Input {:value (v (:right_key c)) :class "mono" :disabled (not can-edit?)
                    :onChange #(sync! [::p/update-config (:id n) :right_key (value %)])}]]
     [field "输出列 (每行 expr AS 别名)"
      [:> ui/TextArea {:rows 5 :class "mono" :value (v (:columns c))
                       :placeholder "lft.order_id AS 订单号, rgt.customer_name AS 客户"
                       :disabled (not can-edit?)
                       :onChange #(sync! [::p/update-config (:id n) :columns (value %)])}]]]))

(defn- aggregate-config [n can-edit?]
  (let [c (:config n)]
    [:div.pl-fields
     [field "分组字段 (每行一个)"
      [:> ui/TextArea {:rows 3 :class "mono" :value (v (:group_by c))
                       :placeholder "category_name"
                       :disabled (not can-edit?)
                       :onChange #(sync! [::p/update-config (:id n) :group_by (value %)])}]]
     [field "聚合指标 (sum/avg/min/max/count)"
      [:> ui/TextArea {:rows 4 :class "mono" :value (v (:metrics c))
                       :placeholder "sum(amount) AS 销售额\ncount(*) AS 订单数"
                       :disabled (not can-edit?)
                       :onChange #(sync! [::p/update-config (:id n) :metrics (value %)])}]]]))

(defn- sort-config [n can-edit?]
  (let [c (:config n)]
    [:div.pl-fields
     [field "排序 (每行 col [ASC|DESC])"
      [:> ui/TextArea {:rows 3 :class "mono" :value (v (:by c))
                       :placeholder "销售额 DESC"
                       :disabled (not can-edit?)
                       :onChange #(sync! [::p/update-config (:id n) :by (value %)])}]]
     [field "最大返回行数"
      [:> ui/InputNumber {:value (:limit c) :min 1 :max 1000 :style {:width "100%"}
                          :disabled (not can-edit?)
                          :onChange #(sync! [::p/update-config (:id n) :limit %])}]]]))

(defn- param-row [n i prm can-edit?]
  [:div.pl-param-row
   [:div.pl-param-line
    [:> ui/Input {:size "small" :value (v (:name prm)) :placeholder "参数名"
                  :class "mono" :disabled (not can-edit?)
                  :onChange #(sync! [::p/update-param (:id n) i :name (value %)])}]
    [:> ui/Select {:size "small" :value (or (:type prm) "string") :style {:width 92}
                   :options (clj->js [{:value "string" :label "字符串"}
                                      {:value "number" :label "数字"}
                                      {:value "integer" :label "整数"}
                                      {:value "boolean" :label "布尔"}])
                   :disabled (not can-edit?)
                   :onChange #(sync! [::p/update-param (:id n) i :type %])}]
    (when can-edit?
      [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                     :aria-label "删除参数"
                     :onClick #(rf/dispatch [::p/remove-param (:id n) i])}])]
   [:div.pl-param-line
    [:> ui/Input {:size "small" :value (v (:default prm)) :placeholder "默认值"
                  :class "mono" :disabled (not can-edit?)
                  :onChange #(sync! [::p/update-param (:id n) i :default (value %)])}]
    [:> ui/Input {:size "small" :value (v (:description prm)) :placeholder "说明"
                  :disabled (not can-edit?)
                  :onChange #(sync! [::p/update-param (:id n) i :description (value %)])}]]])

(defn- output-config [n can-edit?]
  (let [params (or (get-in n [:config :params]) [])]
    [:div.pl-fields
     [field "输出筛选条件（可选）"
      [:> ui/Input {:value (v (get-in n [:config :condition])) :placeholder "thickness_mm >= $min_mm"
                    :disabled (not can-edit?) :class "mono"
                    :onChange #(sync! [::p/update-config (:id n) :condition (value %)])}]]
     [:div.pl-hint "条件作用于前序节点的结果。通过 $参数名 引用下方声明的业务参数。"]
     (for [[i prm] (map-indexed vector params)]
       ^{:key (str i (:name prm))}
       [param-row n i prm can-edit?])
     (when can-edit?
       [:> ui/Button {:size "small" :type "dashed" :block true :icon (ui/i :plus)
                      :onClick #(rf/dispatch [::p/add-param (:id n)])} "添加参数"])
     (when (empty? params)
       [:div.pl-hint "没有声明参数, 接口将不带查询条件。"])]))

(defn- node-inspector [s n can-edit?]
  [:div.pl-inspector
   [:div.pl-inspector-head
    [:div
     [:div.pl-inspector-title
      [:span.pl-node-dot {:style {:background (get p/node-colors (:type n))}}]
      (get p/node-labels (:type n))]
     [:code.pl-node-id (str "节点 " (:id n) " · " (:type n))]]
    (when can-edit?
      [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                     :onClick #(rf/dispatch [::p/delete-node (:id n)])} "删除"])]
   (case (:type n)
     "source" [source-config s n can-edit?]
     "filter" [filter-config n can-edit?]
     "quality" [filter-config n can-edit?]
     "select" [select-config n can-edit?]
     "derive" [derive-config n can-edit?]
     "deduplicate" [deduplicate-config n can-edit?]
     "join" [join-config n can-edit?]
     "aggregate" [aggregate-config n can-edit?]
     "sort" [sort-config n can-edit?]
     "output" [output-config n can-edit?]
     [:div.pl-hint "未知节点类型"])])

(defn- graph-inspector [s]
  (let [g (get-in s [:draft :graph])
        nodes (:nodes g)
        codes (distinct (keep #(get-in % [:config :datasource]) nodes))]
    [:div.pl-inspector
     [:div.pl-inspector-head
      [:div
       [:div.pl-inspector-title "画布概览"]
       [:code.pl-node-id (str (count nodes) " 节点 · " (count (:edges g)) " 连线")]]]
     [:div.pl-fields
      [:div.pl-hint "点选画布中的节点, 在这里修改它的配置。"]
      (when (seq codes)
        [field "涉及数据源"
         [:div.pl-chip-row
          (for [c codes] ^{:key c} [:> ui/Tag {:color "blue"} c])]])
      [:div.pl-node-list
       (for [n nodes]
         ^{:key (:id n)}
         [:div.pl-node-item {:onClick #(rf/dispatch [::p/select-node (:id n)])}
          [:span.pl-node-dot {:style {:background (get p/node-colors (:type n))}}]
          [:span.pl-node-item-type (get p/node-labels (:type n))]
          [:span.pl-node-item-sum (summary n)]])]
      [:div.pl-hint
       "规则: 有且只有一个输出节点; 每个节点最多一条出边; 关联节点必须接满左右两个输入。"]]
     (when-not (:id (:draft s))
       [:> ui/Alert {:type "info" :showIcon true :title "尚未保存" :class "pl-saved-hint"
                     :description "保存时会编译并校验 SQL, 通过后才能发布为数据 API。"}])]))

(defn- inspector [s can-edit?]
  (let [id (:selected s)
        n (some #(when (= id (:id %)) %) (get-in s [:draft :graph :nodes]))]
    [:div.pl-right
     (cond
       (nil? (:draft s)) [:div.pl-inspector
                          [:div.pl-hint "选择或新建编排后, 这里显示节点配置。"]]
       n [node-inspector s n can-edit?]
       :else [graph-inspector s])]))

;; ---------------------------------------------------------------- 试算 / 发布
(defn- result-table [{:keys [columns rows]}]
  (when (seq columns)
    [:> ui/Table
     {:rowKey "__i" :size "small" :scroll #js {:x "max-content" :y 420}
      :pagination #js {:pageSize 20 :showSizeChanger true :pageSizeOptions #js ["20" "50" "100"]
                       :hideOnSinglePage true :size "small"
                       :showTotal (fn [total] (str "共 " total " 行"))}
      :dataSource (clj->js
                   (map-indexed
                    (fn [i row]
                      (assoc (zipmap (map #(str "c" %) (range (count columns)))
                                     (map #(if (nil? %) "∅" (str %)) row))
                             "__i" i))
                    rows))
      :columns (clj->js
                (map-indexed
                 (fn [i c] {:title (str (or (:name c) c))
                            :dataIndex (str "c" i) :key (str "c" i) :ellipsis true})
                 columns))}]))

(defn- source-tags [sources]
  (for [[i x] (map-indexed vector sources)]
    ^{:key i}
    [:> ui/Tag {:color "blue"} (if (map? x) (v (:code x)) (v x))]))

(defn- preview-modal [s]
  (let [{:keys [preview-open? preview-loading? preview preview-params preview-mode]} s
        saved? (= :saved preview-mode)
        declared (p/declared-params (get-in s [(if saved? :current :draft) :graph]))]
    [:> ui/Modal
     {:open (boolean preview-open?) :width 1080 :title (if saved? "运行已保存的编排" "试算 · 编译跨源 SQL 并执行")
      :styles #js {:body #js {:maxHeight "calc(100vh - 180px)" :overflowY "auto"}}
      :onCancel #(rf/dispatch [::p/close-preview])
      :footer (ui/el
               [:> ui/Space
                [:> ui/Button {:onClick #(rf/dispatch [::p/close-preview])} "关闭"]
                [:> ui/Button {:type "primary" :icon (ui/i :play) :loading (boolean preview-loading?)
                               :onClick #(rf/dispatch [::p/open-preview preview-mode])} (if saved? "重新运行" "重新试算")]])}
     [:div.pl-preview
      (when (seq declared)
        [:div.pl-preview-params
         (for [prm declared]
           ^{:key (:name prm)}
           [:div.pl-field
            [:span.pl-field-label (str "参数 " (:name prm)
                                       (when (:description prm) (str " · " (:description prm))))]
            [:> ui/Input {:value (v (get preview-params (keyword (:name prm))))
                          :placeholder (str (or (:type prm) "string"))
                          :onChange #(sync!
                                      [::p/set-preview-param (keyword (:name prm)) (value %)])}]
            (when (and (:default prm) (not= "" (v (:default prm))))
              [:span.pl-hint (str "默认 " (:default prm))])])])
      (if (:error preview)
        [:> ui/TransientAlert {:type "error" :showIcon true :title "试算失败" :description (:error preview)}]
        (when preview
          [:div.pl-preview-body
           [:> ui/Space {:wrap true :size 8}
            (when (:revision preview)
              [:> ui/Tag {:color "green"} (str "已执行修订 " (:revision preview))])
            [:> ui/Tag {:color "blue"}
             (str (or (:row_count preview) 0) " 行 · " (or (:elapsed_ms preview) 0) " ms")]
            (when (:truncated preview) [:> ui/Tag {:color "orange"} "已截断"])
            (source-tags (:sources preview))]
           (for [w (:warnings preview)]
             ^{:key w} [:> ui/TransientAlert {:type "warning" :showIcon true :title w :class "page-alert"}])
           [:div.pl-preview-sql [:div.pl-section-label "编译后的 SQL"]
            [:pre.sql (v (:sql preview))]]
           (when (seq (:sql_params preview))
             [:div.pl-preview-params-view
              [:div.pl-section-label "绑定参数"]
              [:code (pr-str (:sql_params preview))]])
           [result-table preview]]))
      (when (and (nil? preview) (not (:error preview)))
        [:> ui/Skeleton {:active true :paragraph #js {:rows 6}}])]]))

(defn- publish-modal [s]
  (let [{:keys [publish-open? publish-form published busy]} s
        d (:draft s)]
    [:> ui/Modal
     {:open (boolean publish-open?) :width 760
      :title "发布数据 API"
      :onCancel #(rf/dispatch [::p/close-publish])
      :footer (when-not published
                (ui/el
                 [:> ui/Space
                  [:> ui/Button {:onClick #(rf/dispatch [::p/close-publish])} "取消"]
                  [:> ui/Button {:type "primary" :icon (ui/i :rocket) :loading (= :publish busy)
                                 :onClick #(rf/dispatch [::p/publish])} "发布"]]))}
     (cond
       (:error published)
       [:div.pl-fields
        [:> ui/TransientAlert {:type "error" :showIcon true :title "发布失败" :description (:error published)}
         ]
        [:> ui/Button {:type "primary" :onClick #(rf/dispatch [::p/publish])} "重试"]]

       published
       [:div.pl-published
        [:> ui/Alert {:type "success" :showIcon true
                      :title (str "已发布 v" (:version published) " · " (:slug published))
                      :description (str "数据源: " (str/join "、" (:sources published)))}]
        [:div.pl-call
         [:div.pl-section-label "调用地址"]
         [:div.pl-call-row
          [:code.pl-url (api-url (:slug published))]
          [:> ui/Button {:size "small" :icon (ui/i :copy)
                         :onClick #(copy! (api-url (:slug published)))} "复制"]]]
        (when-let [tk (:token published)]
          [:> ui/Alert {:type "warning" :showIcon true
                        :title "Bearer 令牌仅显示一次, 请立即保存"
                        :description
                        (ui/el
                         [:div.pl-token
                          [:code.pl-token-text tk]
                          [:> ui/Button {:size "small" :onClick #(copy! tk)} "复制"]])}])
        [:div.pl-section-label "调用示例"]
        [:pre.sql
         (str "curl " (when (= "post" (:method published)) "-X POST ") "-H \"Authorization: Bearer "
              "$DATA_API_TOKEN"
              "\" \"" (api-url (:slug published)) "\""
              (when (seq (:params published))
                (str "\\\n  -G --data-urlencode \""
                     (:name (first (:params published))) "=...\"")))]
        [:> ui/Space {:wrap true}
         [:> ui/Button {:icon (ui/i :book) :href "/api/open/docs" :target "_blank"} "在线文档"]
         [:> ui/Button {:icon (ui/i :code) :href "/api/open/openapi.json" :target "_blank"} "OpenAPI 3.1"]
         [:> ui/Button {:onClick #(do (rf/dispatch [::p/close-publish])
                                      (rf/dispatch [::p/set-tab "api"]))} "在数据 API 中管理"]]
        [:> ui/Button {:type "primary" :style {:align-self "flex-start"}
                       :onClick #(rf/dispatch [::p/close-publish])} "完成"]]

       :else
       [:div.pl-fields
        [:> ui/Alert {:type "info" :showIcon true
                      :title (str "发布内容: " (v (:name d)) " · " (v (:code d)))
                      :description "发布会冻结当前画布与编译后的 SQL; 之后对编排的修改需要重新发布才会生效。"}]
        [field "API 路径"
         [:> ui/Input {:id "publish-slug" :value (v (:slug publish-form)) :class "mono" :placeholder "sales_by_category" :prefix "/api/open/v1/"
                       :onChange #(sync! [::p/set-publish :slug (value %)])}]]
        [field "请求方法"
         [:> ui/Select {:value (or (:method publish-form) "both") :style {:width "100%"}
                        :options (clj->js [{:label "GET 和 POST" :value "both"}
                                          {:label "仅 GET" :value "get"}
                                          {:label "仅 POST" :value "post"}])
                        :onChange #(sync! [::p/set-publish :method %])}]]
        [field "接口名称"
         [:> ui/Input {:id "publish-name" :value (v (:name publish-form))
                       :onChange #(sync! [::p/set-publish :name (value %)])}]]
        [field "说明"
         [:> ui/TextArea {:rows 3 :value (v (:description publish-form))
                          :onChange #(sync! [::p/set-publish :description (value %)])}]]
        [:div.pl-fields-2
         [field "单次最多返回行数"
          [:> ui/InputNumber {:value (:max_rows publish-form) :min 1 :max 10000
                              :style {:width "100%"}
                              :onChange #(sync! [::p/set-publish :max_rows %])}]]
         [field "超时 (ms)"
          [:> ui/InputNumber {:value (:timeout_ms publish-form) :min 1000 :max 120000 :step 1000
                              :style {:width "100%"}
                              :onChange #(sync! [::p/set-publish :timeout_ms %])}]]]])]))

;; ---------------------------------------------------------------- 数据 API
(defn- api-table [apis loading? can-edit?]
  [:> ui/Table
   {:rowKey "id" :size "middle" :loading (boolean loading?)
    :dataSource (clj->js (or apis []))
    :pagination {:pageSize 10 :hideOnSinglePage true}
    :columns
    (clj->js
     [{:title "接口" :key "api"
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el
                    [:div
                     [:div.pl-api-name (:name a)]
                     [:code (str "/api/open/v1/" (:slug a))]])))}
      {:title "编排" :key "pipeline" :width 150
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el [:div
                           [:div (:pipeline_code a)]
                           [:> ui/Text {:type "secondary" :class "cell-sub"}
                            (str "v" (:version a))]])))}
      {:title "数据源" :key "sources" :width 160
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el
                    (into [:> ui/Space {:size 4 :wrap true}]
                          (map (fn [c] ^{:key c} [:> ui/Tag {:color "blue"} c])
                               (:sources a))))))}
      {:title "参数" :key "params" :width 190
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el
                    (if (seq (:params a))
                      (into [:span]
                            (map (fn [prm]
                                   ^{:key (:name prm)}
                                   [:code {:class "pl-param"} (str ":" (:name prm) " ")])
                                 (:params a)))
                      [:> ui/Text {:type "secondary"} "—"]))))}
      {:title "调用" :key "calls" :width 130
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el [:div
                           [:div (str (or (:call_count a) 0) " 次")]
                           [:> ui/Text {:type "secondary" :class "cell-sub"}
                            (or (fmt/datetime (:last_called_at a)) "尚未调用")]])))}
      {:title "状态" :key "status" :width 120
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)
                       on? (= "published" (:status a))]
                   (ui/el
                    [:> ui/Space {:size 6}
                     [:> ui/Tag {:color (if on? "green" "default")} (if on? "已发布" "已停用")]
                     [:> ui/Switch {:size "small" :checked on? :disabled (not can-edit?)
                                    :onChange #(rf/dispatch
                                                [::p/api-status (:id a)
                                                 (if % "published" "disabled")])}]])))}
      {:title "令牌" :key "token" :width 120
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el [:code (str (v (:token_prefix a)) "…")])))}
      {:title "" :key "actions" :width 210 :align "right"
       :render (fn [_ r]
                 (let [a (js->clj r :keywordize-keys true)]
                   (ui/el
                    [:> ui/Space {:size 4}
                     [:> ui/Button {:size "small" :icon (ui/i :copy) :title "复制调用地址"
                                    :onClick #(copy! (api-url (:slug a)))}]
                     [:> ui/Button {:size "small" :icon (ui/i :book) :title "在线文档"
                                    :href "/api/open/docs" :target "_blank"}]
                     (when can-edit?
                       [:> ui/Popconfirm {:title "重置令牌? 旧令牌将立即失效" :okText "重置" :cancelText "取消"
                                          :onConfirm #(rf/dispatch [::p/rotate-token (:id a)])}
                        [:> ui/Button {:size "small" :icon (ui/i :lock) :title "重置令牌"}]]),
                     (when can-edit?
                       [:> ui/Popconfirm {:title (str "停用接口 " (:slug a) "?") :okText "停用" :cancelText "取消"
                                          :onConfirm #(rf/dispatch [::p/api-status (:id a) "disabled"])}
                        [:> ui/Button {:size "small" :danger true :icon (ui/i :warning)
                                       :title "停用"}]])])))}])}])

(defn- api-panel [s can-edit?]
  [:div.pl-api-page
   [:> ui/Card
    {:title (str "已发布接口 (" (count (or (:apis s) [])) ")")
     :extra (ui/el
             [:> ui/Space {:wrap true :size 8}
              [:> ui/Button {:size "small" :icon (ui/i :reload)
                             :loading (boolean (:apis-loading? s))
                             :onClick #(rf/dispatch [::p/load-apis])} "刷新"]
              [:> ui/Button {:size "small" :icon (ui/i :book)
                             :href "/api/open/docs" :target "_blank"} "在线文档"]
              [:> ui/Button {:size "small" :icon (ui/i :code)
                             :href "/api/open/openapi.json" :target "_blank"} "OpenAPI 3.1"]])
     :class "pl-api-card"}
    [:div.pl-api-intro
     [:> ui/Text {:type "secondary"}
      "对外接口位于 /api/open/v1/, 使用发布时生成的 Bearer 令牌鉴权, 只读且带行数/超时上限; 每次调用写入审计 data_api.call。"]
     [:> ui/Text {:type "secondary"}
      "文档 /api/open/docs 由已发布接口自动生成, 包含各接口参数与 curl 示例。"]]
    (when-let [t (:api-token s)]
      [:> ui/Alert {:type "warning" :showIcon true :closable true :class "pl-token-alert"
                    :title "新令牌已生成 (仅显示一次)"
                    :description (ui/el
                                  [:div.pl-token
                                   [:code.pl-token-text (:token t)]
                                   [:> ui/Button {:size "small" :onClick #(copy! (:token t))} "复制"]])
                    :onClose #(rf/dispatch [::p/dismiss-token])}])
    [api-table (:apis s) (:apis-loading? s) can-edit?]]])

;; ---------------------------------------------------------------- 页面
(defn- studio [s can-edit?]
  (let [d (:draft s)]
    [:div.pl-studio
     [pipeline-list s can-edit?]
     [:div.pl-canvas-col
      (if d
        [:<>
         [toolbar s can-edit?]
         (when-let [id (:id d)] [:a {:href (lineage/href "pipeline" id)} "追溯已保存的编排与规则记录"])
         [palette can-edit?]
         [canvas (:graph d) (:selected s) (:connecting s) can-edit?]]
        [:> ui/Card
         [:> ui/Blank
          {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank)
           :description "从左侧打开一个编排, 或新建 / 生成示例"}
          (when can-edit?
            (ui/el
             [:> ui/Space
              [:> ui/Button {:type "primary" :icon (ui/i :plus)
                             :onClick #(rf/dispatch [::p/new])} "新建编排"]
              [:> ui/Button {:icon (ui/i :bulb)
                             :onClick #(rf/dispatch [::p/sample])} "生成 ERP 示例"]]))]])]
     [inspector s can-edit?]]))

(defn- schedule-modal [s]
  (when (:schedule-open? s)
    (let [form (:schedule-form s)
          current (:schedule s)]
      [:> ui/Modal {:open true :title "编排定时调度" :width 620
                    :okText "保存调度" :cancelText "取消"
                    :confirmLoading (= :schedule (:busy s))
                    :onOk #(rf/dispatch [::p/save-schedule])
                    :onCancel #(rf/dispatch [::p/close-schedule])}
       [:> ui/Alert {:type "info" :showIcon true :style {:marginBottom 16}
                     :title "每次运行都会重新校验数据源权限、行列策略和编排定义"
                     :description "失败会记录错误并在下个周期重试；调度参数用于替换画布中的命名参数。"}]
       [:div.pl-fields
        [field "运行间隔（分钟）"
         [:> ui/InputNumber {:min 5 :max 10080 :value (:interval_minutes form)
                             :style {:width "100%"}
                             :onChange #(sync! [::p/schedule-edit :interval_minutes %])}]]
        [field "启用"
         [:> ui/Switch {:checked (boolean (:enabled form))
                        :onChange #(sync! [::p/schedule-edit :enabled %])}]]
        [field "参数 JSON"
         [:> ui/TextArea {:rows 6 :class "mono" :value (:params-text form)
                          :placeholder "{\"min_amount\": 100}"
                          :onChange #(sync! [::p/schedule-edit :params-text (value %)])}]]]
       (when current
         [:> ui/Descriptions
          {:size "small" :column 2 :bordered true :style {:marginTop 12}
           :items (clj->js [{:key "next" :label "下次运行" :children (or (fmt/datetime (:next_run_at current)) "—")}
                            {:key "status" :label "上次状态" :children (or (:last_status current) "尚未运行")}
                            {:key "finished" :label "上次完成" :children (or (fmt/datetime (:last_finished_at current)) "—")}
                            {:key "rows" :label "返回行数" :children (str (or (:last_row_count current) 0))}
                            {:key "count" :label "累计运行" :children (str (or (:run_count current) 0))}
                            {:key "error" :label "最近错误" :children (or (:last_error current) "—")}])}])
       (when current
         [:> ui/Popconfirm {:title "删除这个调度?" :okText "删除" :cancelText "取消"
                            :onConfirm #(rf/dispatch [::p/delete-schedule])}
          [:> ui/Button {:danger true :style {:marginTop 16} :icon (ui/i :delete)} "删除调度"]])])))

(defn page []
  (let [s @(rf/subscribe [::p/state])
        can-edit? @(rf/subscribe [::subs/can? "model.edit"])
        tab (or (:tab s) "studio")]
    [:div.page.pl-page
     [:div.page-head
      [:h2.page-title "拖拽编排与数据 API"]
      [:> ui/Text {:type "secondary"}
       "把数据源、筛选、关联、聚合节点连成 DAG, 一键编译成跨源 SQL; 发布为带令牌的只读 REST API 与在线文档"]]
     (when-let [e (:error s)]
       [:> ui/TransientAlert {:type "error" :showIcon true :closable true :class "page-alert" :title e
                     :onClose #(rf/dispatch [::p/dismiss-error])}])
     [:> ui/Segmented
      {:value tab :class "pl-tabs"
       :options (clj->js [{:value "studio" :label "编排画布"}
                          {:value "api" :label "数据 API"}])
       :onChange #(rf/dispatch [::p/set-tab %])}]
     (if (= tab "api")
       [api-panel s can-edit?]
       [studio s can-edit?])
     [preview-modal s]
     [publish-modal s]
     [schedule-modal s]]))
