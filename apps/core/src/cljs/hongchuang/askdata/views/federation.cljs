(ns hongchuang.askdata.views.federation
  "跨源联邦视图页 (智治引擎 M4, 指标4): 视图列表、SQL 编辑器、校验/试算、参数化查询。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.federation :as f]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))
(defn- value [e] (.. e -target -value))
(defn- checked-sources [v] (vec (js->clj v)))

(def sample-sql
  (str "SELECT r.name AS region, p.name AS product, count(*) AS feedbacks,\n"
       "       round(avg(f.handling_cost), 2) AS avg_cost\n"
       "FROM qms.field_feedback f\n"
       "JOIN erp.sales_order o ON o.order_no = f.order_no\n"
       "JOIN erp.customer c ON c.customer_id = o.customer_id\n"
       "JOIN erp.region r ON r.region_id = c.region_id\n"
       "JOIN erp.product p ON p.product_id = f.product_id\n"
       "GROUP BY r.name, p.name\n"
       "ORDER BY feedbacks DESC"))

(defn- mode-label [m]
  (case m "attach" "直连" "materialize" "抽取" (or m "—")))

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
                                     (map #(if (nil? %) "∅" (str %))
                                          (take (count columns) (concat row (repeat nil)))))
                             "__i" i))
                    rows))
      :columns (clj->js
                (map-indexed
                 (fn [i c] {:title (or (:name c) (str c)) :dataIndex (str "c" i) :key (str "c" i) :ellipsis true})
                 columns))}]))

(defn- result-block [{:keys [columns rows row_count truncated elapsed_ms sources warnings] :as result}]
  (when result
    [:div.fed-result
     [:> ui/Space {:wrap true :size 8 :class "fed-result-meta"}
      [:> ui/Tag {:color "blue"} (str (or row_count (count rows)) " 行 · " (or elapsed_ms 0) " ms")]
      (when truncated [:> ui/Tag {:color "orange"} "已截断"])
      (map-indexed (fn [i s] ^{:key i} [:> ui/Tag {} (str (:code s) " · " (mode-label (:mode s)) " · "
                                      (str/join "、" (map #(str (:schema %) "." (:table %)) (:tables s))))])
                   sources)]
     (map-indexed (fn [i w] ^{:key i} [:> ui/TransientAlert {:type "warning" :showIcon true :class "page-alert" :title w}])
                  warnings)
     (if (seq columns)
       [result-table {:columns columns :rows rows}]
       [:> ui/Text {:type "secondary"} "查询成功, 没有返回行。"])]))

(defn- validation-block [v]
  (when v
    [:> ui/Alert
     {:type "success" :showIcon true :class "page-alert"
      :title (str "SQL 校验通过 · " (count (:sources v)) " 个数据源"
                  (when (seq (:params v)) (str " · 参数 " (str/join ", " (:params v)))))
      :description (ui/el
                    [:div.fed-validation
                     (for [s (:sources v)]
                       ^{:key (:code s)}
                       [:div.fed-validation-row
                        [:> ui/Tag {:color "blue"} (:code s)]
                        [:> ui/Text {:type "secondary"}
                         (str (:label s) " · " (count (:tables s)) " 张表")]])])}]))

(defn- editor-card [editor datasources]
  (let [editing? (boolean (:id editor))
        options (mapv (fn [d] {:value (:code d) :label (str (:name d) " · " (:code d))}) datasources)]
    [:> ui/Card {:title (if editing? (str "编辑视图 · " (:code editor)) "新建联邦视图")
                 :class "fed-editor"}
     [:div.fed-form
      [:div.fed-field
       [:> ui/Text {:type "secondary"} "编码"]
       [:> ui/Input {:value (:code editor) :disabled editing?
                     :placeholder "小写字母开头, 如 cross_qms_erp"
                     :onChange #(sync! [::f/edit-field :code (value %)])}]]
      [:div.fed-field
       [:> ui/Text {:type "secondary"} "名称"]
       [:> ui/Input {:value (:name editor) :placeholder "如 质量反馈 × 销售"
                     :onChange #(sync! [::f/edit-field :name (value %)])}]]
      [:div.fed-field
       [:> ui/Text {:type "secondary"} "状态"]
       [:> ui/Select {:value (:status editor)
                      :options (clj->js [{:value "active" :label "启用"} {:value "disabled" :label "停用"}])
                      :style {:width "100%"}
                      :onChange #(sync! [::f/edit-field :status %])}]]
      [:div.fed-field.fed-wide
       [:> ui/Text {:type "secondary"} "说明"]
       [:> ui/Input {:value (:description editor) :placeholder "可选: 视图口径与使用场景"
                     :onChange #(sync! [::f/edit-field :description (value %)])}]]
      [:div.fed-field.fed-wide
       [:> ui/Text {:type "secondary"} "涉及数据源"]
       [:> ui/Select {:mode "multiple" :value (clj->js (:sources editor)) :options (clj->js options)
                      :style {:width "100%"} :placeholder "选择 SQL 中引用的数据源"
                      :onChange #(sync! [::f/edit-field :sources (checked-sources %)])}]]
      [:div.fed-field.fed-wide
       [:> ui/Text {:type "secondary"} "视图 SQL"]
       [:> ui/TextArea {:rows 10 :class "mono fed-sql" :value (:sql editor)
                        :placeholder (str "每个表带数据源前缀, 例如:\n\n" sample-sql)
                        :onChange #(sync! [::f/edit-field :sql (value %)])}]]
      [:div.fed-field
       [:> ui/Text {:type "secondary"} "最大返回行数"]
       [:> ui/InputNumber {:value (:max_rows editor) :min 1 :max 5000 :style {:width "100%"}
                           :onChange #(sync! [::f/edit-field :max_rows %])}]]
      [:div.fed-field
       [:> ui/Text {:type "secondary"} "超时 (ms)"]
       [:> ui/InputNumber {:value (:timeout_ms editor) :min 1000 :max 120000 :step 1000 :style {:width "100%"}
                           :onChange #(sync! [::f/edit-field :timeout_ms %])}]]]
     (when (:error editor)
       [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title (:error editor)}])
     [validation-block (:validation editor)]
     [:div.fed-actions
      [:> ui/Space {:wrap true}
       [:> ui/Button {:icon (ui/i :check) :loading (:running? editor)
                      :onClick #(rf/dispatch [::f/validate])} "验证 SQL"]
       [:> ui/Button {:icon (ui/i :play) :loading (:running? editor)
                      :onClick #(rf/dispatch [::f/preview])} "验证并预览"]
       [:> ui/Button {:type "primary" :icon (ui/i :save) :loading (:saving? editor)
                      :onClick #(rf/dispatch [::f/save])} "保存"]
       [:> ui/Button {:onClick #(rf/dispatch [::f/close])} "取消"]]]
     [result-block (:result editor)]]))

(defn- view-table [items loading? can-edit? publishing]
  [:> ui/Table
   {:rowKey "id" :size "middle" :loading (boolean loading?) :dataSource (clj->js (or items []))
    :scroll #js {:x 1000}
    :pagination {:pageSize 10 :hideOnSinglePage true}
    :columns
    (clj->js
     [{:title "视图" :key "name" :width 240
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el
                    [:div
                     [:div.fed-name (:name v)]
                     [:> ui/Text {:type "secondary" :class "cell-sub"} (:code v)]
                     (when-not (str/blank? (:description v))
                       [:div [:> ui/Text {:type "secondary" :class "cell-sub"} (:description v)]])])))}
      {:title "数据源" :key "sources" :width 150
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el
                    (into [:> ui/Space {:size 4 :wrap true}]
                          (map (fn [c] ^{:key c} [:> ui/Tag {:color "blue"} c]) (:sources v))))))}
      {:title "参数" :key "params" :width 90
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el
                    (if (seq (:params v))
                      (into [:span] (map (fn [p] ^{:key p} [:code {:class "fed-param"} (str "$" p " ")])) (:params v))
                      [:> ui/Text {:type "secondary"} "—"]))))}
      {:title "状态" :key "status" :width 80
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el (if (= "active" (:status v))
                            [:> ui/Tag {:color "green"} "启用"]
                            [:> ui/Tag {} "停用"]))))}
      {:title "限额" :key "limits" :width 110
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el [:> ui/Text {:type "secondary"}
                           (str (:max_rows v) " 行 / " (:timeout_ms v) " ms")])))}
      {:title "更新" :key "updated" :width 140
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el [:div
                           [:div (or (fmt/datetime (:updated_at v)) "—")]
                           [:> ui/Text {:type "secondary" :class "cell-sub"}
                            (str "修订 " (:revision v) (when (:updated_by_name v) (str " · " (:updated_by_name v))))]])))}
      {:title "操作" :key "actions" :width 200 :align "right" :fixed "right"
       :render (fn [_ r]
                 (let [v (js->clj r :keywordize-keys true)]
                   (ui/el
                    [:> ui/Space {:size 4 :wrap true}
                     [:> ui/Button {:size "small" :icon (ui/i :play)
                                    :onClick #(rf/dispatch [::f/open-query v])} "查询"]
                     (when can-edit?
                       [:> ui/Popconfirm {:title (str "把 “" (:name v) "” 发布为只读数据 API?")
                                          :description "将冻结当前 SQL 与参数，并生成 Bearer 令牌、在线文档和 OpenAPI。"
                                          :okText "发布" :cancelText "取消"
                                          :onConfirm #(rf/dispatch [::f/publish v])}
                        [:> ui/Button {:size "small" :type "primary" :icon (ui/i :rocket)
                                       :loading (= publishing (:id v))} "发布 API"]])
                     (when can-edit?
                       [:> ui/Button {:size "small" :icon (ui/i :edit)
                                      :onClick #(rf/dispatch [::f/edit (:id v)])} "编辑"])
                     (when can-edit?
                       [:> ui/Popconfirm {:title (str "删除视图 " (:name v) "?") :okText "删除" :cancelText "取消"
                                          :onConfirm #(rf/dispatch [::f/delete (:id v)])}
                        [:> ui/Button {:size "small" :danger true :icon (ui/i :delete)} "删除"]])])))}])}])

(defn- delta-rows [before after]
  (let [remaining (frequencies before)]
    (second
      (reduce (fn [[counts rows] row]
                (if (pos? (get counts row 0))
                  [(update counts row dec) rows]
                  [counts (conj rows row)]))
              [remaining []] after))))

(defn- comparison [previous result]
  (when previous
    (let [added (delta-rows (:rows previous) (:rows result))
          removed (delta-rows (:rows result) (:rows previous))]
      [:div.fed-compare
       [:h4 (str "同参数复查 · 新增 " (count added) " 行，移出 " (count removed) " 行")]
       (when (or (:truncated previous) (:truncated result))
         [:> ui/Text {:type "warning"} "结果有截断，比较范围仅含两次返回的行。"])
       (for [[title rows] [["本次新增" added] ["上次有、本次移出" removed]] :when (seq rows)]
         ^{:key title} [:div [:b title] [result-table {:columns (:columns result) :rows (take 10 rows)}]
                        (when (> (count rows) 10) [:small "仅展示前 10 行"])])])))

(defn- query-modal [q]
  (when q
    (let [{:keys [view params result error running?]} q]
      [:> ui/Modal {:open true :width 960 :footer nil
                    :title (str "查询视图 · " (:name view))
                    :styles #js {:body #js {:maxHeight "calc(100vh - 180px)" :overflowY "auto"}}
                    :onCancel #(rf/dispatch [::f/close-query])}
       [:> ui/Space {:orientation "vertical" :size 12 :style {:width "100%"}}
        (when (seq (:params view))
          [:div.fed-params
           (for [p (:params view)]
             ^{:key p}
             [:div.fed-field
              [:> ui/Text {:type "secondary"} (str "参数 $" p)]
              [:> ui/Input {:value (get params p "") :disabled running? :placeholder p
                            :onChange #(sync! [::f/query-param p (value %)])}]])])
        [:div
         [:> ui/Button {:type "primary" :loading (boolean running?)
                        :onClick #(rf/dispatch [::f/run-query])} "执行"]]
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])
        [result-block result]
        [comparison (:previous q) result]]])))

(defn page []
  (let [{:keys [items loading? error editor publishing published]} @(rf/subscribe [::f/state])
        q @(rf/subscribe [::f/query])
        datasources (:items @(rf/subscribe [::s/sources]))
        can-edit? @(rf/subscribe [::subs/can? "model.edit"])]
    [:div.page
     [:div.page-head
      [:h2.page-title "跨源联邦视图"]
      [:> ui/Text {:type "secondary"} "一份 SQL 跨多个库直连计算, 保存后可参数化调用"]
      [:span.grow]
      [:> ui/Button {:icon (ui/i :swap)
                     :onClick #(rf/dispatch [:hongchuang.askdata.events/navigate :guide {}])} "跨源向导"]]
     (when published
       [:> ui/Alert {:type "success" :showIcon true :closable true :class "page-alert"
                     :title (str "已发布 /api/open/v1/" (:slug published) " · v" (:version published))
                     :description (ui/el
                                   [:div
                                    (when-let [token (:token published)]
                                      [:div [:b "Bearer 令牌仅显示一次："] [:code token]])
                                    [:div [:a {:href "/api/open/docs" :target "_blank"} "在线文档"] " · "
                                     [:a {:href "/api/open/openapi.json" :target "_blank"} "OpenAPI 3.1"]]])
                     :onClose #(rf/dispatch [::f/dismiss-published])}])
     (when error [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title error}])
     [:> ui/Card {:title (str "视图 (" (count items) ")")
                  :extra (when can-edit?
                           (ui/el [:> ui/Button {:type "primary" :icon (ui/i :plus)
                                                 :onClick #(rf/dispatch [::f/new])} "新建视图"]))}
      [view-table items loading? can-edit? publishing]]
     (when editor
       [editor-card editor (filter #(not= "disabled" (:status %)) datasources)])
     [query-modal q]]))
