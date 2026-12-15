(ns hongchuang.askdata.views.model
  "指标管理 (06 §3.2) 与 版本发布 (06 §3.6) 页面, antd 版本。
  表单状态仍由 re-frame 持有 (antd Form 只负责布局与校验提示), 受控输入用 sync! 同步渲染。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.model.events :as me]
   [hongchuang.askdata.model.form :as form]
   [hongchuang.askdata.model.subs :as ms]
   [hongchuang.askdata.router :as router]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.chart :as chart]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync!
  "受控输入: 同步更新 app-db 并立即重渲染, 避免 React 在异步渲染前把光标/选中状态恢复成旧值。"
  [ev]
  (rf/dispatch-sync ev)
  (r/flush))

(defn- on-value [path] (fn [e] (sync! [::me/edit path (.. e -target -value)])))
(defn- on-select [path] (fn [v] (sync! [::me/edit path (js->clj v)])))
(defn- opts [pairs] (clj->js (for [[v l] pairs] {:value v :label l})))
(defn- ref-opts [items] (clj->js (for [{:keys [ref label]} items] {:value ref :label (str label " · " ref)})))
(def search-opts {:optionFilterProp "label"})

(def type-names {"simple" "原子" "ratio" "比率" "derived" "派生"})
(def type-colors {"simple" "blue" "ratio" "purple" "derived" "cyan"})
(def kind-names {"metric" "指标" "dimension" "维度" "dataset" "数据集" "relationship" "关系" "term" "同义词"})

(defn- status-of [{:keys [status pending]}]
  (cond
    (and pending (= "deprecated" status)) ["error" "废弃 · 待发布"]
    (= "deprecated" status) ["default" "已废弃"]
    pending ["warning" "草稿 · 未发布"]
    :else ["success" "已发布"]))

;; ---------------------------------------------------------------- 未发布变更提示
(defn changes-banner []
  (let [{:keys [count]} @(rf/subscribe [::ms/changes])
        can-publish? @(rf/subscribe [::subs/can? "model.publish"])]
    (when (pos? count)
      [:> ui/Alert {:class "changes-banner" :type "warning" :showIcon true :banner true
                    :title (str "工作区有 " count " 项未发布变更, 问数仍使用当前生效版本")
                    :action (ui/el (if can-publish?
                                     [:> ui/Button {:size "small" :type "primary" :icon (ui/i :rocket)
                                                    :onClick #(rf/dispatch [::me/open-publish])} "查看并发布"]
                                     [:> ui/Text {:type "secondary"} "需要有发布权限的人发布"]))}])))

;; ---------------------------------------------------------------- 指标列表
(defn metrics-page []
  (let [{:keys [items deprecated-count total]} @(rf/subscribe [::ms/table-items])
        {:keys [q show-deprecated? loading?]} @(rf/subscribe [::ms/model])
        by-ref (into {} (map (juxt :ref identity)) items)
        rec #(get by-ref (gobj/get % "ref"))
        all-tags (sort (distinct (mapcat :tags items)))
        go! #(rf/dispatch [::ev/navigate :metric {:ref %}])]
    [:div.page
     [changes-banner]
     [:> ui/Card {:title (ui/el [:span "指标 " [:> ui/Text {:type "secondary"} (str total " 个")]])
                  :extra (ui/el [:> ui/Button {:type "primary" :icon (ui/i :plus) :onClick #(go! "new")} "新建指标"])}
      [:> ui/Flex {:gap 16 :align "center" :class "toolbar"}
       [:> ui/Search {:id "metric-search" :aria-label "搜索指标" :allowClear true :style {:maxWidth 360}
                      :placeholder "搜索名称、ref、标签、同义词" :value (or q "")
                      :onChange #(sync! [::me/set-query (.. % -target -value)])}]
       [:span.grow]
       [:label.switch-label
        [:> ui/Switch {:size "small" :checked (boolean show-deprecated?) :onChange #(rf/dispatch [::me/show-deprecated %])}]
        (str " 显示已废弃 (" deprecated-count ")")]]
      [:> ui/Table
       {:rowKey "ref" :size "middle" :loading (boolean loading?)
        :pagination {:pageSize 20 :hideOnSinglePage true :showSizeChanger false :showTotal (fn [t] (str "共 " t " 个"))}
        :onRow (fn [r] #js {:onClick #(go! (gobj/get r "ref")) :style #js {:cursor "pointer"}})
        :dataSource (clj->js (map #(select-keys % [:ref]) items))
        :columns
        (clj->js
         [{:title "名称" :key "label" :width 180
           :sorter (fn [a b] (compare (:label (rec a)) (:label (rec b))))
           :render (fn [_ r] (let [m (rec r)] (ui/el [:a.metric-link {:href (router/href :metric {:ref (:ref m)})
                                                                      :on-click (fn [e] (.preventDefault e) (.stopPropagation e) (go! (:ref m)))}
                                                     (:label m)])))}
          {:title "ref" :key "ref" :render (fn [_ r] (ui/el [:code (gobj/get r "ref")]))}
          {:title "类型" :key "type" :width 90
           :filters (for [[k v] type-names] {:text v :value k})
           :onFilter (fn [v r] (= v (:type (rec r))))
           :render (fn [_ r] (let [t (:type (rec r))] (ui/el [:> ui/Tag {:color (type-colors t)} (type-names t t)])))}
          {:title "负责人" :key "owner" :width 120 :render (fn [_ r] (or (:owner (rec r)) "—"))}
          {:title "标签" :key "tags"
           :filters (for [t all-tags] {:text t :value t})
           :onFilter (fn [v r] (boolean (some #{v} (:tags (rec r)))))
           :render (fn [_ r] (ui/el [:span (for [t (:tags (rec r))] ^{:key t} [:> ui/Tag {} t])]))}
          {:title "状态" :key "status" :width 140
           :render (fn [_ r] (let [[s t] (status-of (rec r))] (ui/el [:> ui/Badge {:status s :text t}])))}
          {:title "最近修改" :key "updated_at" :width 150
           :sorter (fn [a b] (compare (:updated_at (rec a)) (:updated_at (rec b))))
           :render (fn [_ r] (fmt/datetime (:updated_at (rec r))))}])}]]]))

;; ---------------------------------------------------------------- 编辑器: 表单
(defn- item
  "表单项: label 通过 htmlFor 绑定控件 id。"
  [{:keys [label id err extra]} control]
  [:> ui/FormItem {:label label :htmlFor id :validateStatus (when err "error") :help err :extra extra}
   control])

(defn- filter-row [i {:keys [ref op values]} dims]
  (let [dim (some #(when (= ref (:ref %)) %) dims)
        vl (:value_labels dim)
        vs (if (string? values) (form/parse-values values) (vec values))]
    [:> ui/Flex {:gap 8 :class "filter-row" :align "center"}
     [:> ui/Select {:aria-label "过滤维度" :placeholder "选择维度" :value (not-empty ref) :style {:width 220}
                    :showSearch search-opts :options (ref-opts dims) :onChange (on-select [:filters i :ref])}]
     [:> ui/Select {:aria-label "运算符" :value op :style {:width 96} :options (opts form/filter-ops)
                    :onChange (on-select [:filters i :op])}]
     (if (form/no-value-ops op)
       [:> ui/Text {:type "secondary" :class "grow"} "无需取值"]
       [:> ui/Select {:aria-label "取值" :class "grow" :mode (if (seq vl) "multiple" "tags") :value (clj->js vs)
                      :placeholder (if (seq vl) "选择取值" "输入取值后回车") :tokenSeparators #js ["," "，"]
                      :options (when (seq vl) (clj->js (for [[code lbl] vl] {:value (name code) :label lbl})))
                      :onChange (on-select [:filters i :values])}])
     [:> ui/Button {:type "text" :danger true :aria-label "删除条件" :icon (ui/i :delete)
                    :onClick #(rf/dispatch [::me/remove-filter i])}]]))

(defn- simple-fields [m errs {:keys [datasets dimensions]}]
  (let [time-dims (filter #(= "time" (:type %)) dimensions)]
    [:<>
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:span 10}
       [item {:label "数据集" :id "f-dataset" :err (:dataset errs)}
        [:> ui/Select {:id "f-dataset" :placeholder "选择数据集" :value (not-empty (get-in m [:measure :dataset]))
                       :showSearch search-opts :onChange (on-select [:measure :dataset])
                       :options (clj->js (for [{:keys [ref label datasource]} datasets]
                                           {:value ref :label (str label " · " ref " (" datasource ")")}))}]]]
      [:> ui/Col {:span 6}
       [item {:label "聚合" :id "f-agg"}
        [:> ui/Select {:id "f-agg" :value (get-in m [:measure :agg]) :options (opts form/aggs) :onChange (on-select [:measure :agg])}]]]
      [:> ui/Col {:span 8}
       [item {:label "时间维度" :id "f-time"}
        [:> ui/Select {:id "f-time" :allowClear true :placeholder "无 (不支持按时间分析)" :value (not-empty (:time_dimension m))
                       :options (ref-opts time-dims) :onChange (on-select [:time_dimension])}]]]]
     [item {:label "度量表达式" :id "f-expr" :err (:measure-expr errs)
            :extra "只能引用本数据集的列; ANSI 表达式, 编译时转写到 PostgreSQL / MySQL; 不允许子查询与窗口函数。"}
      [:> ui/Input {:id "f-expr" :class "mono" :value (get-in m [:measure :expr])
                    :placeholder "例如 amount_excl_tax 或 amount_excl_tax - cost_amount" :onChange (on-value [:measure :expr])}]]
     [:> ui/FormItem {:label "口径过滤" :validateStatus (when (:filters errs) "error") :help (:filters errs)}
      [:div.filters
       (for [[i f] (map-indexed vector (:filters m))] ^{:key i} [filter-row i f dimensions])
       [:> ui/Button {:type "dashed" :icon (ui/i :plus) :onClick #(rf/dispatch [::me/add-filter])} "添加条件"]]]]))

(defn- ratio-fields [m errs {:keys [metrics]}]
  (let [o (ref-opts (remove #(= (:ref %) (:ref m)) metrics))]
    [:> ui/Row {:gutter 16 :align "middle"}
     [:> ui/Col {:span 11}
      [item {:label "分子" :id "f-num" :err (:numerator errs)}
       [:> ui/Select {:id "f-num" :placeholder "选择指标" :value (not-empty (:numerator m)) :showSearch search-opts
                      :options o :onChange (on-select [:numerator])}]]]
     [:> ui/Col {:span 2 :class "ratio-op"} "÷"]
     [:> ui/Col {:span 11}
      [item {:label "分母" :id "f-den" :err (:denominator errs)}
       [:> ui/Select {:id "f-den" :placeholder "选择指标" :value (not-empty (:denominator m)) :showSearch search-opts
                      :options o :onChange (on-select [:denominator])}]]]
     [:> ui/Col {:span 24}
      [:> ui/Text {:type "secondary"} "分子分母各自按自己的口径与时间维度聚合后再相除; 比率不可跨维度相加。"]]]))

(defn- derived-fields [m errs {:keys [metrics]}]
  [:<>
   [item {:label "表达式" :id "f-dexpr" :err (:expr errs) :extra "用花括号引用其他指标, 仅允许 + − × ÷、括号与常数。"}
    [:> ui/TextArea {:id "f-dexpr" :class "mono" :autoSize #js {:minRows 2 :maxRows 5} :value (:expr m)
                     :placeholder "{metric.sales_revenue} - {metric.return_amount}" :onChange (on-value [:expr])}]]
   [:> ui/Select {:aria-label "插入指标引用" :placeholder "插入指标引用…" :value nil :style {:width 320} :showSearch search-opts
                  :options (ref-opts (remove #(= (:ref %) (:ref m)) metrics))
                  :onChange #(sync! [::me/edit [:expr] (str (:expr m) (when (seq (:expr m)) " ") "{" % "}")])}]])

(defn- basic-card [m errs new? all-tags]
  [:> ui/Card {:title "基本信息" :size "small"}
   [:> ui/Row {:gutter 16}
    [:> ui/Col {:span 12}
     [item {:label "名称" :id "f-label" :err (:label errs)}
      [:> ui/Input {:id "f-label" :value (:label m) :placeholder "例如 净销售收入" :onChange (on-value [:label])}]]]
    [:> ui/Col {:span 12}
     [item {:label "ref" :id "f-ref" :err (:ref errs) :extra (when new? "发布后不可修改; 问数计划与审计用它引用指标。")}
      [:> ui/Input {:id "f-ref" :class "mono" :value (:ref m) :disabled (not new?) :onChange (on-value [:ref])}]]]
    [:> ui/Col {:span 12}
     [item {:label "负责人" :id "f-owner"}
      [:> ui/Input {:id "f-owner" :value (or (:owner m) "") :placeholder "例如 财务部" :onChange (on-value [:owner])}]]]
    [:> ui/Col {:span 12}
     [item {:label "标签" :id "f-tags"}
      [:> ui/Select {:id "f-tags" :mode "tags" :value (clj->js (let [t (:tags m)] (if (string? t) (form/parse-values t) t)))
                     :placeholder "输入后回车" :tokenSeparators #js ["," "，"]
                     :options (clj->js (for [t all-tags] {:value t :label t})) :onChange (on-select [:tags])}]]]]])

(defn- calc-card [m errs meta]
  [:> ui/Card {:title "计算口径" :size "small"}
   [:> ui/FormItem {:label "类型"}
    [:> ui/RadioGroup {:optionType "button" :buttonStyle "solid" :value (:type m) :aria-label "指标类型"
                       :options (clj->js (for [[k n _] form/types] {:value k :label n}))
                       :onChange #(sync! [::me/switch-type (.. % -target -value)])}]
    [:div.type-hint (some (fn [[k _ h]] (when (= k (:type m)) h)) form/types)]]
   (case (:type m)
     "simple" [simple-fields m errs meta]
     "ratio" [ratio-fields m errs meta]
     "derived" [derived-fields m errs meta]
     nil)])

(defn- display-card [m meta]
  (let [{:keys [unit decimals scale]} (:format m)
        allowed (:allowed_dimensions m)
        whitelist? (vector? allowed)
        reachable (form/preview-dimensions (dissoc m :allowed_dimensions) meta)]
    [:> ui/Card {:title "展示与分析" :size "small"}
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:span 8}
       [item {:label "单位" :id "f-unit"}
        [:> ui/Input {:id "f-unit" :value (or unit "") :placeholder "元 / % / 盒…" :onChange (on-value [:format :unit])}]]]
      [:> ui/Col {:span 8}
       [item {:label "小数位" :id "f-decimals"}
        [:> ui/InputNumber {:id "f-decimals" :min 0 :max 6 :style {:width "100%"} :value decimals
                            :onChange #(sync! [::me/edit [:format :decimals] %])}]]]
      [:> ui/Col {:span 8}
       [item {:label "可加性" :id "f-additivity"}
        [:> ui/Select {:id "f-additivity" :value (:additivity m) :options (opts form/additivities) :onChange (on-select [:additivity])}]]]]
     (when (= unit "元")
       [:> ui/FormItem
        [:> ui/Checkbox {:checked (= scale "auto") :onChange #(sync! [::me/edit [:format :scale] (if (.. % -target -checked) "auto" "")])}
         "自动换算为万元 / 亿元"]])
     [:> ui/FormItem {:label "可用维度"}
      [:> ui/RadioGroup {:value (if whitelist? "white" "all") :onChange #(sync! [::me/toggle-allowed (= "white" (.. % -target -value))])
                         :options (clj->js [{:value "all" :label (str "全部可达维度" (when (= "simple" (:type m)) (str " (" (count reachable) " 个)")))}
                                            {:value "white" :label "白名单"}])}]
      (when whitelist?
        [:> ui/Select {:mode "multiple" :aria-label "维度白名单" :class "allowed-select" :value (clj->js allowed)
                       :placeholder "选择允许分析的维度" :showSearch search-opts
                       :options (ref-opts (if (= "simple" (:type m)) reachable (:dimensions meta)))
                       :onChange #(sync! [::me/set-allowed-dims (js->clj %)])}])]]))

(defn- text-card [m {:keys [terms object new? synonym-draft]}]
  [:> ui/Card {:title "口径说明与同义词" :size "small"}
   [item {:label "口径说明 (原样展示在答案的“口径”里)" :id "f-deftext"}
    [:> ui/TextArea {:id "f-deftext" :autoSize #js {:minRows 2 :maxRows 6} :value (or (:definition_text m) "")
                     :onChange (on-value [:definition_text])}]]
   [:> ui/FormItem {:label "同义词" :extra (if new? "保存后可添加同义词。" "同义词立即写入工作区, 发布后问数可识别。")}
    (when-not new?
      [:> ui/Flex {:gap 6 :wrap true :align "center" :class "syns"}
       (for [{:keys [id text]} terms]
         ^{:key id}
         [:> ui/Tag {:class "syn" :closable true
                     :onClose (fn [e] (.preventDefault e) (rf/dispatch [::me/delete-synonym id]))} text])
       [:> ui/Input {:size "small" :style {:width 170} :placeholder "添加同义词, 回车确认"
                     :aria-label (str "为 " (:label object) " 添加同义词") :value (or synonym-draft "")
                     :onChange #(sync! [::me/add-synonym-draft (.. % -target -value)])
                     :onPressEnter #(rf/dispatch [::me/add-synonym synonym-draft])}]])]])

;; ---------------------------------------------------------------- 编辑器: 试算与引用
(defn preview-card [{:keys [form preview]} meta]
  (let [{:keys [time grain dimension loading? result error]} preview
        dims (form/preview-dimensions form meta)
        opt (when (and result (:chart result)) (chart/option (:chart result) result))]
    [:> ui/Card {:title "试算" :size "small" :class "preview-card"
                 :extra (ui/el [:> ui/Text {:type "secondary"} "用编辑中的定义直接查询, 无需保存"])}
     [:> ui/Flex {:gap 8 :wrap true :class "preview-opts"}
      [:> ui/Select {:aria-label "时间范围" :value time :style {:width 112} :options (opts form/time-presets)
                     :onChange #(sync! [::me/preview-opt :time %])}]
      [:> ui/Select {:aria-label "时间粒度" :value grain :style {:width 100} :options (opts form/grains)
                     :onChange #(sync! [::me/preview-opt :grain %])}]
      [:> ui/Select {:aria-label "分组维度" :value (not-empty dimension) :allowClear true :placeholder "不分组" :style {:flex 1 :minWidth 120}
                     :showSearch search-opts :options (ref-opts dims) :onChange #(sync! [::me/preview-opt :dimension (or % "")])}]
      [:> ui/Button {:type "primary" :icon (ui/i :play) :loading (boolean loading?) :onClick #(rf/dispatch [::me/preview])} "运行"]]
     (cond
       error [:> ui/TransientAlert {:type "error" :showIcon true :title "试算失败"
                           :description (ui/el [:div [:div (:message error)]
                                                (for [[i e] (map-indexed vector (:errors error))] ^{:key i} [:div [:code (:ref e)] " " (:message e)])])}]
       result [:div.preview-result
               (when (seq (:text result)) [:> ui/Paragraph {:class "preview-text"} (:text result)])
               (when opt [chart/echart opt])
               [chart/table result {:page-size 12}]
               [:> ui/Collapse {:size "small" :ghost true :class "sql-collapse"
                                :items (clj->js [{:key "sql" :label (str "生成的 SQL · " (:dialect result) " · " (:datasource result) " · " (:exec_ms result) " ms")
                                                  :children (ui/el [:pre.sql (:sql result)])}])}]]
       :else [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "选择时间与维度后点击“运行”"}])]))

(defn- refs-card [{:keys [used-by]}]
  (when (or (seq (:metrics used-by)) (seq (:terms used-by)))
    [:> ui/Card {:title "被引用" :size "small"}
     [:> ui/Flex {:gap 6 :wrap true}
      (for [{:keys [ref label]} (:metrics used-by)]
        ^{:key ref} [:> ui/Tag {:color "blue" :class "used-tag" :onClick #(rf/dispatch [::ev/navigate :metric {:ref ref}])} label])
      (when (seq (:terms used-by)) [:> ui/Tag {} "同义词: " (str/join "、" (:terms used-by))])]]))

(defn- history-card [{:keys [history]}]
  (when (seq history)
    [:> ui/Card {:title "修改历史" :size "small"}
     [:> ui/Timeline {:items (clj->js (for [h (take 8 history)]
                                        {:key (:revision h)
                                         :content (ui/el [:div [:b "r" (:revision h)] " " (:change_note h)
                                                          [:div [:> ui/Text {:type "secondary"} (:changed_by h) " · " (fmt/datetime (:changed_at h))]]])}))}]]))

;; ---------------------------------------------------------------- 编辑器页
(defn- status-tag [{:keys [object new?]} dirty? items]
  (let [pending (:pending (some #(when (= (:ref object) (:ref %)) %) items))]
    (cond
      new? [:> ui/Tag {:color "orange"} "新建 · 未保存"]
      dirty? [:> ui/Tag {:color "orange"} "有未保存修改"]
      (= "deprecated" (:status object)) [:> ui/Tag {} (if pending "已废弃 · 待发布" "已废弃")]
      pending [:> ui/Tag {:color "gold"} "草稿 · 未发布"]
      :else [:> ui/Tag {:color "green"} "已发布"])))

(defn metric-page [_ref]
  (let [{:keys [form object new? saving? error] :as editor} @(rf/subscribe [::ms/editor])
        {:keys [items]} @(rf/subscribe [::ms/model])
        meta @(rf/subscribe [::ms/meta])
        dirty? @(rf/subscribe [::ms/dirty?])
        errs (merge (when dirty? @(rf/subscribe [::ms/field-errors])) (:fields error))
        restore? (= "deprecated" (:status object))]
    (cond
      (and (nil? form) (:error editor)) [:div.page [:> ui/Result {:status "404" :title "指标不存在" :subTitle (:error editor)}]]
      (nil? form) [:div.page [:> ui/Card [:> ui/Skeleton {:active true}]]]
      :else
      [:div.page
       [changes-banner]
       [:div.page-head
        [:> ui/Button {:type "text" :icon (ui/i :back) :aria-label "返回指标列表" :onClick #(rf/dispatch [::ev/navigate :metrics {}])}]
        [:div.grow
         [:> ui/Flex {:gap 10 :align "center"}
          [:h2.page-title (if (str/blank? (:label form)) "新建指标" (:label form))]
          [status-tag editor dirty? items]]
         [:> ui/Text {:type "secondary" :class "mono"}
          (if new? "尚未保存" (str (:ref object) " · revision " (:revision object) " · " (fmt/datetime (:updated_at object))))]]
        [:> ui/Space
         (when (and dirty? (not new?))
           [:> ui/Button {:icon (ui/i :undo) :onClick #(rf/dispatch [::me/reset-form])} "放弃修改"])
         (when (and (not new?) (not restore?))
           [:> ui/Popconfirm {:title "废弃该指标?" :description "发布后问数将不再使用它; 被其他指标引用时发布会被阻止。"
                              :okText "废弃" :cancelText "取消" :okButtonProps #js {:danger true}
                              :onConfirm #(rf/dispatch [::me/deprecate])}
            [:> ui/Button {:danger true :icon (ui/i :delete)} "废弃"]])
         [:> ui/Button {:type "primary" :icon (ui/i :save) :loading (boolean saving?)
                        :disabled (not (or new? dirty? restore?)) :onClick #(rf/dispatch [::me/save])}
          (if restore? "恢复为草稿" "保存草稿")]]]
       (when (= 409 (:status error))
         [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title (:message error)
                       :action (ui/el [:> ui/Button {:size "small" :onClick #(rf/dispatch [::me/reload-latest])} "载入最新版本 (丢弃我的修改)"])}])
       [:> ui/Form {:layout "vertical" :component false}
        [:> ui/Row {:gutter 16}
         [:> ui/Col {:xs 24 :xl 14}
          [:> ui/Flex {:vertical true :gap 16}
           [basic-card form errs new? (sort (distinct (mapcat :tags items)))]
           [calc-card form errs meta]
           [display-card form meta]
           [text-card form editor]]]
         [:> ui/Col {:xs 24 :xl 10}
          [:> ui/Flex {:vertical true :gap 16 :class "side-col"}
           [preview-card editor meta]
           [refs-card editor]
           [history-card editor]]]]]])))

(defn leave-modal [_route]
  (let [{:keys [confirm]} @(rf/subscribe [::ms/editor])]
    [:> ui/Modal {:open (= :leave (:kind confirm)) :title "放弃未保存的修改?"
                  :okText "放弃修改并离开" :cancelText "继续编辑" :okButtonProps #js {:danger true}
                  :onOk #(rf/dispatch [::me/discard-and-go]) :onCancel #(rf/dispatch [::me/cancel-confirm])}
     [:p "当前指标的修改尚未保存, 离开后这些修改会丢失。"]]))

;; ---------------------------------------------------------------- 发布
(def change-tags [[:added "新增" "green"] [:changed "修改" "orange"] [:removed "删除" "red"]])

(def check-names {"intent" "意图" "plan" "计划" "chart" "图表" "result" "结果" "trace" "追溯" "sql_executed" "安全"
                  "pipeline" "链路" "clarify" "澄清" "reject" "拒答"})

(defn- eval-step
  "发布前评测: 候选版本已生成 (未生效), 后台逐题评测; 结束后决定是否激活。"
  [{:keys [candidate eval-run eval-error]}]
  (let [{:keys [status summary results]} eval-run
        {:keys [total done passed failed]} summary
        running? (#{"starting" "running"} status)
        bad (remove :passed results)]
    [:div.pre-eval
     [:> ui/Alert {:type "info" :showIcon true
                   :title (str "候选版本 " (:version_label candidate) " 已生成, 还没有生效")
                   :description (if (and eval-run (not running?))
                                  "已用验收用例评测这个版本 (以各用例的提问人身份走完整问数链路)。"
                                  "正在用验收用例评测这个版本 (以各用例的提问人身份走完整问数链路); 评测完再决定是否激活。")}]
     (cond
       eval-error [:> ui/Alert {:type "warning" :showIcon true :title (str "无法评测: " eval-error)
                                :description "可以不经评测直接激活, 或关闭后稍后在评测页运行。"}]
       running? [:div.pre-eval-progress
                 [:> ui/Progress {:percent (if (pos? (or total 0)) (Math/round (* 100 (/ (or done 0) total))) 0) :status "active"}]
                 [:> ui/Text {:type "secondary"} (str "已完成 " (or done 0) " / " (or total "…") " 个用例")]]
       :else
       [:<>
        [:> ui/Flex {:gap 24 :align "center" :class "pre-eval-stats"}
         [:> ui/Statistic {:title "通过" :value (str passed " / " total)
                           :styles #js {:content #js {:color (if (zero? failed) "#2F9E6E" "#C23030")}}}]
         (if (zero? failed)
           [:> ui/Alert {:type "success" :showIcon true :title "全部通过, 可以激活"}]
           [:> ui/Alert {:type "error" :showIcon true :title (str failed " 个用例未通过")
                         :description "激活后问数会使用这个版本; 建议先查看失败原因, 修改后重新发布。"}])]
        (when (seq bad)
          [:ul.plain.pre-eval-fails
           (for [{:keys [code question checks]} (take 8 bad)]
             ^{:key code}
             [:li [:code code] " " question " "
              (for [{:keys [name]} (remove :ok checks)] ^{:key name} [:> ui/Tag {:color "red"} (check-names name name)])])
           (when (> (count bad) 8) [:li (str "… 共 " (count bad) " 个, 在评测页查看全部")])])])]))

(defn publish-modal []
  (let [{:keys [open? validating? validation publishing? error label notes step cases eval? candidate eval-run eval-error] :as st}
        @(rf/subscribe [::ms/publish])
        changes @(rf/subscribe [::ms/changes])
        n (or (:count changes) 0)
        evaluating? (= step :eval)
        done? (and eval-run (not (#{"starting" "running"} (:status eval-run))))
        all-passed? (and done? (zero? (get-in eval-run [:summary :failed])))]
    [:> ui/Modal
     {:open (boolean open?) :title "发布语义模型" :width 720 :mask #js {:closable false}
      :styles #js {:body #js {:maxHeight "calc(100vh - 200px)" :overflowY "auto"}}
      :onCancel #(rf/dispatch [::me/close-publish])
      :footer
      (ui/el
       (if evaluating?
         [:> ui/Space {}
          [:> ui/Button {:onClick #(rf/dispatch [::me/close-publish])}
           (if done? "暂不激活" "关闭 (评测在后台继续)")]
          [:> ui/Button {:onClick #(do (rf/dispatch [::me/close-publish]) (rf/dispatch [::ev/navigate :eval {}]))
                         :disabled (not done?)} "在评测页查看"]
          [:> ui/Button {:type "primary" :danger (and done? (not all-passed?)) :loading (boolean publishing?)
                         :disabled (not (or done? eval-error))
                         :onClick #(rf/dispatch [::me/activate-candidate])}
           (cond all-passed? (str "激活 " (:version_label candidate))
                 (or done? eval-error) "仍然激活"
                 :else "评测中…")]]
         [:> ui/Space {}
          [:> ui/Button {:onClick #(rf/dispatch [::me/close-publish])} "取消"]
          [:> ui/Button {:type "primary" :loading (boolean publishing?)
                         :disabled (boolean (or validating? (not (:ok validation)) (zero? n)))
                         :onClick #(rf/dispatch [::me/publish])}
           (if eval? (str "下一步: 评测 " cases " 个用例") "发布并生效")]]))}
     [:> ui/Steps {:size "small" :class "publish-steps" :current (cond (not evaluating?) 0 (not done?) 1 :else 2)
                   :items (clj->js [{:title "变更与校验"} {:title "评测"} {:title "生效"}])}]
     (if evaluating?
       [eval-step st]
       [:div.publish
        [:h4 "变更 " [:> ui/Text {:type "secondary"} (form/release-diff-summary changes)]]
        (if (zero? n)
          [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "工作区与当前生效版本一致, 没有需要发布的变更"}]
          [:div.change-list-wrap
           [:ul.change-list
            (for [[k tag color] change-tags
                  {:keys [kind ref label]} (get changes k)]
              ^{:key (str tag ref)}
              [:li [:> ui/Tag {:color color} tag] [:span.kind (kind-names kind kind)] [:b label] [:code ref]])]])
        [:h4 "校验"]
        (cond
          validating? [:> ui/Flex {:gap 8 :align "center"} [:> ui/Spin {:size "small"}]
                       [:> ui/Text {:type "secondary"} "正在校验引用关系、表达式, 并在数据源上 EXPLAIN…"]]
          (:ok validation) [:> ui/Alert {:type "success" :showIcon true
                                         :title (str "校验通过" (when (seq (:warnings validation)) (str " · " (count (:warnings validation)) " 条提醒")))
                                         :description (when (seq (:warnings validation))
                                                        (ui/el [:ul.plain (for [[i w] (map-indexed vector (:warnings validation))]
                                                                            ^{:key i} [:li [:code (:ref w)] " " (:message w)])]))}]
          validation [:> ui/Alert {:type "error" :showIcon true :title "校验未通过, 不能发布"
                                   :description (ui/el [:ul.plain (for [[i e] (map-indexed vector (:errors validation))]
                                                                    ^{:key i} [:li [:code (:ref e)] " " (:message e)])])}]
          :else nil)
        [:div.publish-form
         [:> ui/Form {:layout "vertical" :component false}
          [:> ui/Row {:gutter 16}
           [:> ui/Col {:span 10}
            [item {:label "版本号" :id "publish-label"}
             [:> ui/Input {:id "publish-label" :value label :placeholder "留空自动生成 (日期-序号)"
                           :onChange #(sync! [::me/publish-field :label (.. % -target -value)])}]]]
           [:> ui/Col {:span 14}
            [item {:label "发布说明" :id "publish-notes"}
             [:> ui/Input {:id "publish-notes" :value notes :placeholder "例如 新增净销售收入"
                           :onChange #(sync! [::me/publish-field :notes (.. % -target -value)])}]]]]]]
        (when (pos? (or cases 0))
          [:label.switch-label.pre-eval-switch
           [:> ui/Switch {:size "small" :checked (boolean eval?) :aria-label "发布前评测"
                          :onChange #(sync! [::me/publish-field :eval? %])}]
           (str " 发布前先评测 (" cases " 个验收用例; 先生成候选版本, 评测后再决定是否激活)")])
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])
        [:> ui/Text {:type "secondary"}
         (if eval? "评测期间问数仍使用当前生效版本。" "发布后立即对所有问数生效; 如有问题可在 “版本与发布” 中一键回滚。")]])]))

;; ---------------------------------------------------------------- 版本列表
(defn- diff-item [tag color {:keys [kind ref label fields definition]}]
  {:key (str tag ref)
   :label (ui/el [:span.diff-head [:> ui/Tag {:color color} tag] [:span.kind (kind-names kind kind)] [:b label] [:code ref]
                  (when (seq fields) [:> ui/Text {:type "secondary"} (str (count fields) " 处修改")])])
   :children
   (ui/el
    (if (seq fields)
      [:table.diff-fields
       [:thead [:tr [:th "字段"] [:th "之前"] [:th "之后"]]]
       [:tbody (for [{:keys [path before after]} fields]
                 ^{:key path}
                 [:tr [:td (form/field-name path) [:div.mono-sm path]]
                  [:td.before [:span.mono-sm (form/show-value before)]]
                  [:td.after [:span.mono-sm (form/show-value after)]]])]]
      [:pre.sql.diff-def (js/JSON.stringify (clj->js (dissoc definition :ref)) nil 2)]))})

(defn release-diff-drawer [releases]
  (let [{:keys [open? id against loading? data error]} @(rf/subscribe [::ms/diff])
        {:keys [base target added removed changed]} data
        others (remove #(= id (:id %)) releases)]
    [:> ui/Drawer {:open (boolean open?) :size 860 :destroyOnHidden true :onClose #(rf/dispatch [::me/close-diff])
                   :title (str "版本对比 · " (or (some #(when (= id (:id %)) (:version_label %)) releases) ""))}
     [:div.diff
      [:> ui/Flex {:gap 8 :align "center" :wrap true}
       [:> ui/Text {} (if (= "workspace" against) "工作区相对" "相对于")]
       [:> ui/Select {:aria-label "对比基准" :style {:width 280} :value against :showSearch true :optionFilterProp "label"
                      :options (clj->js (concat [{:value "previous" :label "上一个版本"}
                                                 {:value "workspace" :label "工作区 (看这个版本之后改了什么)"}]
                                                (for [r others] {:value (str (:id r)) :label (str (:version_label r) (when (:notes r) (str " · " (:notes r))))})))
                      :onChange #(rf/dispatch [::me/open-diff id %])}]
       (when (and base (not= "workspace" against))
         [:> ui/Text {:type "secondary"} (str (:version_label base) " → " (:version_label target))])]
      (cond
        loading? [:div.diff-loading [:> ui/Spin]]
        error [:> ui/TransientAlert {:type "error" :showIcon true :title error}]
        (nil? base) [:> ui/Alert {:type "info" :showIcon true :title "这是第一个版本, 没有可以对比的上一版本"}]
        (zero? (:count data)) [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "两边的语义模型完全一致"}]
        :else
        [:<>
         [:div.diff-summary (form/release-diff-summary data)]
         [:> ui/Collapse {:size "small" :class "diff-list"
                          :defaultActiveKey (clj->js (map #(str "修改" (:ref %)) (take 3 changed)))
                          :items (clj->js (concat (map #(diff-item "修改" "orange" %) changed)
                                                  (map #(diff-item "新增" "green" %) added)
                                                  (map #(diff-item "删除" "red" %) removed)))}]])]]))

(defn releases-page []
  (let [releases @(rf/subscribe [::ms/releases])
        {:keys [releases-loading?]} @(rf/subscribe [::ms/model])
        can-publish? @(rf/subscribe [::subs/can? "model.publish"])
        by-id (into {} (map (juxt :id identity)) releases)
        rec #(get by-id (gobj/get % "id"))
        active-id (some #(when (:active %) (:id %)) releases)]
    [:div.page
     [changes-banner]
     [:> ui/Card {:title "版本与发布" :class "release-list-card"
                  :extra (when can-publish?
                           (ui/el [:> ui/Button {:type "primary" :icon (ui/i :rocket) :onClick #(rf/dispatch [::me/open-publish])} "新建发布"]))}
      [:> ui/Paragraph {:type "secondary" :class "release-list-intro"}
       "每次发布都会生成版本快照。问数使用当前生效版本，切换至历史版本即可回滚。"]
      [:> ui/Table
       {:rowKey "id" :size "middle" :loading (boolean releases-loading?)
        :scroll #js {:x 1040}
        :pagination {:pageSize 10 :hideOnSinglePage true}
        :rowClassName (fn [r] (if (:active (rec r)) "row-active" ""))
        :dataSource (clj->js (map #(select-keys % [:id]) releases))
        :columns
        (clj->js
         [{:title "版本号" :key "v" :width 180
           :render (fn [_ r] (let [x (rec r)]
                               (ui/el [:div.release-version [:b (:version_label x)]
                                       (cond (:active x) [:> ui/Tag {:color "green" :icon (ui/i :check)} "当前生效"]
                                             (nil? (:activated_at x)) [:> ui/Tooltip {:title "发布前评测生成的版本, 还没有生效过"}
                                                                       [:> ui/Tag {:color "gold"} "候选"]])])))}
          {:title "评测" :key "eval" :width 90
           :render (fn [_ r] (let [{:keys [eval_status eval_summary]} (rec r)
                                   {:keys [passed total done]} eval_summary]
                               (ui/el (cond
                                        (nil? eval_status) [:> ui/Text {:type "secondary"} "—"]
                                        (= "running" eval_status) [:> ui/Tag {:color "processing"} (str "评测中 " (or done 0) "/" total)]
                                        (= passed total) [:> ui/Tag {:color "success"} (str "通过 " passed "/" total)]
                                        :else [:> ui/Tag {:color "error"} (str "通过 " passed "/" total)]))))}
          {:title "说明" :key "notes" :width 240
           :render (fn [_ r] (ui/el [:div.release-notes (or (not-empty (:notes (rec r))) "—")]))}
          {:title "发布人" :key "by" :width 100 :render (fn [_ r] (or (:published_by (rec r)) "系统"))}
          {:title "发布时间" :key "at" :width 145 :render (fn [_ r] (fmt/datetime (:published_at (rec r))))}
          {:title "快照" :key "hash" :width 120 :render (fn [_ r] (ui/el [:code (some-> (:snapshot_hash (rec r)) (clojure.core/subs 7 19))]))}
          {:title "操作" :key "op" :width 165 :fixed "right"
           :render (fn [_ r]
                     (let [x (rec r)]
                       (ui/el [:> ui/Space {:size 4}
                               [:> ui/Button {:size "small" :aria-label (str "对比 " (:version_label x))
                                              :onClick #(rf/dispatch [::me/open-diff (:id x)])} "对比"]
                               (when (and can-publish? (not (:active x)))
                                 [:> ui/Popconfirm {:title (str "切换到 " (:version_label x) "?")
                                                    :description "之后的问数立即使用该版本的指标与口径。"
                                                    :okText "确认切换" :cancelText "取消"
                                                    :onConfirm #(rf/dispatch [::me/activate x])}
                                  [:> ui/Button {:size "small" :icon (ui/i :swap)}
                                   (cond (nil? (:activated_at x)) "激活"
                                         (and active-id (< (:id x) active-id)) "回滚到此版本"
                                         :else "切换到此版本")]])])))}])}]]
     [release-diff-drawer releases]]))
