(ns hongchuang.askdata.views.admin
  "管理 (06 §3.9): 用户与角色 · 数据权限 (行级策略 / 数据源授权 / 指标授权 / 模拟) · 审计日志 · 问数运营。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.admin :as a]
   [hongchuang.askdata.trace :as t]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.model.subs :as ms]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))
(defn- opts [pairs] (clj->js (for [[v l] pairs] {:value v :label l})))
(defn- by [k xs] (into {} (map (juxt k identity)) xs))

;; ================================================================ 用户与角色
(defn- attr-text [attrs]
  (str/join "; " (for [[k v] attrs] (str (name k) ": " (if (sequential? v) (str/join "、" v) v)))))

(defn- user-modal [{:keys [modal roles saving?]}]
  (let [{:keys [form error kind]} modal
        edit #(fn [v] (sync! [::a/edit-modal :users [%] (js->clj v)]))
        val #(fn [e] (sync! [::a/edit-modal :users [%] (.. e -target -value)]))]
    (when (and (:open? modal) (= kind :user))
      [:> ui/Modal {:open true :title (if (:id form) (str "编辑用户 " (:username form)) "新建用户") :width 620 :destroyOnHidden true
                    :okText "保存" :cancelText "取消" :confirmLoading (boolean saving?)
                    :onOk #(rf/dispatch [::a/save-user]) :onCancel #(rf/dispatch [::a/close-modal :users])}
       [:> ui/Form {:layout "vertical" :requiredMark false}
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "用户名" :htmlFor "u-username"}
           [:> ui/Input {:id "u-username" :value (:username form) :disabled (some? (:id form)) :onChange (val :username)}]]]
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "姓名" :htmlFor "u-name"}
           [:> ui/Input {:id "u-name" :value (:display_name form) :onChange (val :display_name)}]]]]
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "角色" :htmlFor "u-roles"}
           [:> ui/Select {:id "u-roles" :mode "multiple" :value (clj->js (or (:roles form) [])) :onChange (edit :roles)
                          :options (clj->js (for [rl roles] {:value (:code rl) :label (str (:name rl) " · " (:code rl))}))}]]]
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label (if (:id form) "重置密码" "初始密码") :htmlFor "u-password" :extra (if (:id form) "留空表示不修改" "至少 8 位")}
           [:> ui/Password {:id "u-password" :autoComplete "new-password" :value (:password form) :onChange (val :password)}]]]]
        [:> ui/FormItem {:label "属性" :extra "行级策略用 ${user.属性名} 引用, 如 regions = 华东大区 (值 * 表示不限制)"}
         [:div.attr-rows
          (for [[i {:keys [key values]}] (map-indexed vector (:attrs form))]
            ^{:key i}
            [:> ui/Flex {:gap 8 :align "center"}
             [:> ui/Input {:aria-label "属性名" :class "mono" :style {:width 140} :value key :placeholder "regions"
                           :onChange #(sync! [::a/edit-modal :users [:attrs i :key] (.. % -target -value)])}]
             [:> ui/Select {:aria-label (str "属性值 " key) :mode "tags" :class "grow" :value (clj->js (or values [])) :placeholder "输入后回车"
                            :tokenSeparators #js ["," "，"] :onChange #(sync! [::a/edit-modal :users [:attrs i :values] (js->clj %)])}]
             [:> ui/Button {:type "text" :danger true :icon (ui/i :delete) :aria-label "删除属性"
                            :onClick #(sync! [::a/edit-modal :users [:attrs] (vec (concat (take i (:attrs form)) (drop (inc i) (:attrs form))))])}]])
          [:> ui/Button {:size "small" :icon (ui/i :plus) :onClick #(sync! [::a/edit-modal :users [:attrs] (conj (vec (:attrs form)) {:key "" :values []})])}
           "添加属性"]]]
        [:> ui/FormItem {:label "状态"}
         [:> ui/Switch {:checked (not= "disabled" (:status form)) :checkedChildren "启用" :unCheckedChildren "停用"
                        :onChange #(sync! [::a/edit-modal :users [:status] (if % "active" "disabled")])}]]
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]])))

(defn- role-modal [{:keys [modal permissions saving?]}]
  (let [{:keys [form error kind]} modal]
    (when (and (:open? modal) (= kind :role))
      [:> ui/Modal {:open true :title (if (:id form) (str "编辑角色 " (:code form)) "新建角色") :width 560 :destroyOnHidden true
                    :okText "保存" :cancelText "取消" :confirmLoading (boolean saving?)
                    :onOk #(rf/dispatch [::a/save-role]) :onCancel #(rf/dispatch [::a/close-modal :users])}
       [:> ui/Form {:layout "vertical" :requiredMark false}
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 10}
          [:> ui/FormItem {:label "编码" :htmlFor "r-code"}
           [:> ui/Input {:id "r-code" :class "mono" :value (:code form) :disabled (some? (:id form))
                         :onChange #(sync! [::a/edit-modal :users [:code] (.. % -target -value)])}]]]
         [:> ui/Col {:span 14}
          [:> ui/FormItem {:label "名称" :htmlFor "r-name"}
           [:> ui/Input {:id "r-name" :value (:name form) :onChange #(sync! [::a/edit-modal :users [:name] (.. % -target -value)])}]]]]
        [:> ui/FormItem {:label "功能权限"}
         [:> ui/CheckboxGroup {:value (clj->js (or (:permissions form) [])) :onChange #(sync! [::a/edit-modal :users [:permissions] (js->clj %)])
                                :options (clj->js (for [p permissions] {:value p :label (a/permission-names p p)}))}]]
        [:> ui/Alert {:type "info" :showIcon true :title "数据范围不在这里配置: 能看哪些数据源、指标与行由 “数据权限” 决定。"}]
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]])))

(defn users-page []
  (let [{:keys [items roles loading?] :as st} @(rf/subscribe [::a/state :users])
        me @(rf/subscribe [::subs/user])
        uby (by :id items) rby (by :id roles) rcode (into {} (map (juxt :code :name)) roles)
        urec #(get uby (gobj/get % "id")) rrec #(get rby (gobj/get % "id"))]
    [:div.page
     [:> ui/Card {:title (ui/el [:span "用户 " [:> ui/Text {:type "secondary"} (str (count items) " 个")]])
                  :extra (ui/el [:> ui/Button {:type "primary" :icon (ui/i :plus)
                                               :onClick #(rf/dispatch [::a/open-modal :users {:kind :user :form {:roles ["viewer"] :attrs [] :status "active"}}])}
                                 "新建用户"])}
      [:> ui/Table
       {:rowKey "id" :size "middle" :loading (boolean loading?) :pagination {:pageSize 20 :hideOnSinglePage true}
        :dataSource (clj->js (map #(select-keys % [:id]) items))
        :columns
        (clj->js
         [{:title "用户" :key "u"
           :render (fn [_ r] (let [u (urec r)] (ui/el [:div.table-cell [:b (:display_name u)] [:span.cell-sub.mono-sm (:username u)]])))}
          {:title "角色" :key "roles"
           :render (fn [_ r] (ui/el [:span (for [c (:roles (urec r))] ^{:key c} [:> ui/Tag {:color "blue"} (rcode c c)])]))}
          {:title "属性 (行级权限变量)" :key "attrs" :render (fn [_ r] (or (not-empty (attr-text (:attributes (urec r)))) "—"))}
          {:title "状态" :key "status" :width 90
           :render (fn [_ r] (ui/el (if (= "disabled" (:status (urec r))) [:> ui/Badge {:status "default" :text "停用"}]
                                         [:> ui/Badge {:status "success" :text "启用"}])))}
          {:title "最近登录" :key "login" :width 150 :render (fn [_ r] (or (fmt/datetime (:last_login_at (urec r))) "—"))}
          {:title "" :key "act" :width 80
           :render (fn [_ r] (let [u (urec r)]
                               (ui/el [:> ui/Button {:type "link" :size "small" :aria-label (str "编辑 " (:username u))
                                                     :onClick #(rf/dispatch [::a/open-modal :users {:kind :user :form (assoc (select-keys u [:id :username :display_name :email :roles :status])
                                                                                                                              :attrs (a/attrs->rows (:attributes u)))}])}
                                       (if (= (:id u) (:id me)) "编辑 (我)" "编辑")])))}])}]]
     [:> ui/Card {:title "角色"
                  :extra (ui/el [:> ui/Button {:icon (ui/i :plus) :onClick #(rf/dispatch [::a/open-modal :users {:kind :role :form {:permissions ["ask"]}}])} "新建角色"])}
      [:> ui/Table
       {:rowKey "id" :size "middle" :pagination false
        :dataSource (clj->js (map #(select-keys % [:id]) roles))
        :columns
        (clj->js
         [{:title "角色" :key "r" :width 200
           :render (fn [_ r] (let [x (rrec r)] (ui/el [:div.table-cell [:b (:name x)] [:span.cell-sub.mono-sm (:code x)]])))}
          {:title "功能权限" :key "p"
           :render (fn [_ r] (ui/el [:span (for [p (:permissions (rrec r))] ^{:key p} [:> ui/Tag {} (a/permission-names p p)])]))}
          {:title "用户数" :key "n" :width 80 :align "right" :render (fn [_ r] (:user_count (rrec r)))}
          {:title "" :key "act" :width 80
           :render (fn [_ r] (let [x (rrec r)]
                               (ui/el [:> ui/Button {:type "link" :size "small" :aria-label (str "编辑角色 " (:code x))
                                                     :onClick #(rf/dispatch [::a/open-modal :users {:kind :role :form (select-keys x [:id :code :name :permissions])}])}
                                       "编辑"])))}])}]]
     [user-modal st]
     [role-modal st]]))

;; ================================================================ 数据权限
(defn- policy-modal [{:keys [modal saving? roles datasources]}]
  (let [{:keys [form error]} modal
        meta @(rf/subscribe [::ms/meta])
        edit #(fn [v] (sync! [::a/edit-modal :policies [%] (js->clj v)]))]
    (when (:open? modal)
      [:> ui/Modal {:open true :title (if (:id form) "编辑行级策略" "新建行级策略") :width 640 :destroyOnHidden true
                    :okText "保存" :cancelText "取消" :confirmLoading (boolean saving?)
                    :onOk #(rf/dispatch [::a/save-row-policy]) :onCancel #(rf/dispatch [::a/close-modal :policies])}
       [:> ui/Form {:layout "vertical" :requiredMark false}
        [:> ui/FormItem {:label "名称" :htmlFor "p-name"}
         [:> ui/Input {:id "p-name" :value (:name form) :placeholder "如: 销售按大区隔离"
                       :onChange #(sync! [::a/edit-modal :policies [:name] (.. % -target -value)])}]]
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "适用角色" :htmlFor "p-role" :extra "不选 = 所有角色"}
           [:> ui/Select {:id "p-role" :allowClear true :placeholder "所有角色" :value (:role_id form) :onChange (edit :role_id)
                          :options (clj->js (for [rl roles] {:value (:id rl) :label (:name rl)}))}]]]
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "按哪个维度限制" :htmlFor "p-dim"}
           [:> ui/Select {:id "p-dim" :showSearch true :optionFilterProp "label" :value (:dim_ref form) :onChange (edit :dim_ref)
                          :options (clj->js (for [d (:dimensions meta)] {:value (:ref d) :label (str (:label d) " · " (:ref d))}))}]]]]
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 6}
          [:> ui/FormItem {:label "运算"} [:> ui/Select {:value (:op form) :options (opts [["in" "属于"] ["=" "等于"]]) :onChange (edit :op)}]]]
         [:> ui/Col {:span 18}
          [:> ui/FormItem {:label "取值" :htmlFor "p-value" :extra "${user.属性名} 取用户属性 (在 “用户与角色” 里设置), 或写 JSON 数组如 [\"华东大区\"]"}
           [:> ui/Input {:id "p-value" :class "mono" :value (:value_expr form) :placeholder "${user.regions}"
                         :onChange #(sync! [::a/edit-modal :policies [:value_expr] (.. % -target -value)])}]]]]
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "只对这些数据源生效" :htmlFor "p-ds" :extra "不选 = 所有数据源"}
           [:> ui/Select {:id "p-ds" :mode "multiple" :value (clj->js (or (:datasources form) [])) :onChange (edit :datasources)
                          :options (clj->js (for [d datasources] {:value (:code d) :label (str (:name d) " · " (:code d))}))}]]]
         [:> ui/Col {:span 12}
          [:> ui/FormItem {:label "豁免角色" :htmlFor "p-exempt"}
           [:> ui/Select {:id "p-exempt" :mode "multiple" :value (clj->js (or (:exempt_role_ids form) [])) :onChange (edit :exempt_role_ids)
                          :options (clj->js (for [rl roles] {:value (:id rl) :label (:name rl)}))}]]]]
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]])))

(defn- simulate-card [{:keys [sim]}]
  (let [users (:items @(rf/subscribe [::a/state :users]))
        {:keys [user_id question loading? result]} sim]
    [:> ui/Card {:title "模拟" :class "sim-card"}
     [:> ui/Paragraph {:type "secondary"} "以某个用户的身份理解一句问题 (不执行 SQL), 看审批结果: 会注入哪些过滤, 或因为什么被拒绝。"]
     [:> ui/Flex {:gap 8 :vertical true}
      [:> ui/Select {:aria-label "模拟用户" :placeholder "选择用户" :value user_id
                     :options (clj->js (for [u users] {:value (:id u) :label (str (:display_name u) " · " (str/join "、" (:roles u)))}))
                     :onChange #(rf/dispatch [::a/edit-sim :user_id %])}]
      [:> ui/Search {:aria-label "模拟问题" :enterButton "模拟" :loading (boolean loading?)
                     :placeholder "如: 上个月各大区销售收入" :value (or question "")
                     :onChange #(sync! [::a/edit-sim :question (.. % -target -value)])
                     :onSearch #(rf/dispatch [::a/simulate])}]]
     (when result
       (let [{:keys [plan decision user]} result]
         [:div.sim-result
          [:> ui/Descriptions {:size "small" :column 1 :bordered true
                               :items (clj->js [{:key "u" :label "身份" :children (str (:display_name user) " · " (str/join "、" (:roles user))
                                                                                     (when (seq (:attributes user)) (str " · " (attr-text (:attributes user)))))}
                                                {:key "p" :label "理解为" :children (str (:intent plan) ": " (str/join "、" (:metrics plan))
                                                                                       (when (seq (:dimensions plan)) (str " · 按 " (str/join "、" (:dimensions plan))))
                                                                                       (when (seq (:filters plan)) (str " · " (str/join "; " (:filters plan)))))}])}]
          (cond
            (nil? decision) [:> ui/Alert {:type "info" :showIcon true :title (str "不需要审批: " (or (:clarify plan) (:reject plan) (:intent plan)))}]
            (= "approved" (:result decision))
            [:> ui/Alert {:type "success" :showIcon true :title "审批通过"
                          :description (or (:injected_summary decision) "不注入任何过滤 (该用户不受行级策略限制)")}]
            :else [:> ui/Alert {:type "error" :showIcon true :title "拒绝执行" :description (:message decision)}])]))]))

(def col-modes [["mask" "脱敏" "orange"] ["deny" "禁止" "red"] ["allow" "允许" "green"]])

(defn- column-card [{:keys [column_policies sensitive_dimensions roles col]} meta]
  (let [cby (by :id column_policies) crec #(get cby (gobj/get % "id"))
        rname (into {} (map (juxt :id :name)) roles)
        mode-tag (fn [m] (let [[_ l c] (some #(when (= m (first %)) %) col-modes)] [:> ui/Tag {:color c} l]))]
    [:> ui/Card {:title "列级策略 (脱敏)" :class "col-card"}
     [:> ui/Paragraph {:type "secondary"}
      "对某个维度: 脱敏 = 可以分组、列出, 但结果显示为 张*、138****5678, 且不能按它筛选; 禁止 = 问到就拒绝。"
      "优先级: 角色专属 > 所有角色 > 维度的敏感级别 (在数据集页设置); 用户有多个角色时取最宽松的。"]
     [:> ui/Flex {:gap 8 :wrap true :class "toolbar"}
      [:> ui/Select {:aria-label "列级策略角色" :style {:width 150} :value (or (:role_id col) "all")
                     :options (clj->js (cons {:value "all" :label "所有角色"} (for [rl roles] {:value (:id rl) :label (:name rl)})))
                     :onChange #(rf/dispatch [::a/edit-col :role_id %])}]
      [:> ui/Select {:aria-label "列级策略维度" :placeholder "维度" :style {:width 240} :showSearch true :optionFilterProp "label"
                     :value (:dim_ref col)
                     :options (clj->js (for [d (:dimensions meta)] {:value (:ref d) :label (str (:label d) " · " (:ref d))}))
                     :onChange #(rf/dispatch [::a/edit-col :dim_ref %])}]
      [:> ui/Select {:aria-label "列级策略模式" :style {:width 100} :value (or (:mode col) "mask")
                     :options (opts (map (juxt first second) col-modes)) :onChange #(rf/dispatch [::a/edit-col :mode %])}]
      [:> ui/Button {:icon (ui/i :plus) :disabled (not (:dim_ref col)) :onClick #(rf/dispatch [::a/save-column-policy])} "添加"]]
     [:> ui/Table
      {:rowKey "id" :size "small" :pagination false
       :dataSource (clj->js (map #(select-keys % [:id]) column_policies))
       :locale #js {:emptyText (ui/el [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "没有列级策略"}])}
       :columns
       (clj->js
        [{:title "维度" :key "d" :render (fn [_ r] (let [x (crec r)] (ui/el [:div.table-cell [:b (:dim_label x)] [:span.cell-sub.mono-sm (:dim_ref x)]])))}
         {:title "角色" :key "r" :width 120 :render (fn [_ r] (let [x (crec r)] (if (:role_id x) (rname (:role_id x)) "所有角色")))}
         {:title "模式" :key "m" :width 110
          :render (fn [_ r] (let [x (crec r)]
                              (ui/el [:> ui/Select {:size "small" :style {:width 84} :value (:mode x) :aria-label (str "模式 " (:dim_ref x))
                                                    :options (opts (map (juxt first second) col-modes))
                                                    :onChange #(rf/dispatch [::a/save-column-policy (assoc (select-keys x [:id :role_id :dim_ref]) :mode %)])}])))}
         {:title "" :key "act" :width 50
          :render (fn [_ r] (let [x (crec r)]
                              (ui/el [:> ui/Popconfirm {:title "删除这条列级策略?" :okText "删除" :cancelText "取消"
                                                        :onConfirm #(rf/dispatch [::a/delete-column-policy (:id x)])}
                                      [:> ui/Button {:type "text" :danger true :size "small" :icon (ui/i :delete)
                                                     :aria-label (str "删除列级策略 " (:dim_ref x))}]])))}])}]
     (when (seq sensitive_dimensions)
       [:div.sensitive-dims
        [:> ui/Text {:type "secondary"} "维度的敏感级别 (对所有人的默认): "]
        (for [{:keys [ref label sensitive]} sensitive_dimensions]
          ^{:key ref} [:span [:b label] " " (mode-tag sensitive)])])]))

(defn policies-page []
  (let [{:keys [row_policies metric_grants datasource_grants datasources roles loading? grant] :as st} @(rf/subscribe [::a/state :policies])
        meta @(rf/subscribe [::ms/meta])
        pby (by :id row_policies) rname (into {} (map (juxt :id :name)) roles)
        rcode (into {} (map (juxt :code :name)) roles)
        prec #(get pby (gobj/get % "id"))
        granted (set (map (juxt :role :datasource) datasource_grants))
        gby (by :id metric_grants) grec #(get gby (gobj/get % "id"))]
    [:div.page
     [:> ui/Row {:gutter 16 :align "top"}
      [:> ui/Col {:xs 24 :xl 15}
       [:> ui/Card {:title "行级策略" :class "toolbar"
                    :extra (ui/el [:> ui/Button {:type "primary" :icon (ui/i :plus)
                                                 :onClick #(rf/dispatch [::a/open-modal :policies {:form {:op "in" :value_expr "${user.regions}" :enabled true}}])}
                                   "新建策略"])}
        [:> ui/Table
         {:rowKey "id" :size "small" :loading (boolean loading?) :pagination false
          :dataSource (clj->js (map #(select-keys % [:id]) row_policies))
          :locale #js {:emptyText (ui/el [:> ui/Blank {:description "没有行级策略: 有数据源权限的人能看到全部行"}])}
          :columns
          (clj->js
           [{:title "策略" :key "n" :render (fn [_ r] (let [p (prec r)] (ui/el [:div.table-cell [:b (:name p)]
                                                                               [:span.cell-sub (str "适用: " (if (:role_id p) (rname (:role_id p)) "所有角色")
                                                                                                    (when (seq (:exempt_role_ids p)) (str " · 豁免: " (str/join "、" (map rname (:exempt_role_ids p))))))]])))}
            {:title "规则" :key "rule" :render (fn [_ r] (let [p (prec r)] (ui/el [:span (:dim_label p) " " (if (= "in" (:op p)) "属于" "等于") " " [:code (:value_expr p)]])))}
            {:title "数据源" :key "ds" :width 100 :render (fn [_ r] (or (not-empty (str/join "、" (get-in (prec r) [:scope :datasources]))) "全部"))}
            {:title "启用" :key "on" :width 60
             :render (fn [_ r] (let [p (prec r)]
                                 (ui/el [:> ui/Switch {:size "small" :checked (boolean (:enabled p)) :aria-label (str "启用 " (:name p))
                                                       :onChange #(rf/dispatch [::a/save-row-policy (assoc (select-keys p [:id :name :role_id :dim_ref :op :value_expr :exempt_role_ids])
                                                                                                          :datasources (get-in p [:scope :datasources]) :enabled %)])}])))}
            {:title "" :key "act" :width 110
             :render (fn [_ r] (let [p (prec r)]
                                 (ui/el [:> ui/Space {:size 2}
                                         [:> ui/Button {:type "link" :size "small"
                                                        :onClick #(rf/dispatch [::a/open-modal :policies {:form (assoc (select-keys p [:id :name :role_id :dim_ref :op :value_expr :exempt_role_ids :enabled])
                                                                                                                       :datasources (get-in p [:scope :datasources]))}])} "编辑"]
                                         [:> ui/Popconfirm {:title (str "删除策略 “" (:name p) "”?") :description "删除后受限用户会看到全部行 (在其数据源权限内)。"
                                                            :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                                                            :onConfirm #(rf/dispatch [::a/delete-row-policy (:id p)])}
                                          [:> ui/Button {:type "text" :danger true :size "small" :icon (ui/i :delete) :aria-label (str "删除策略 " (:name p))}]]])))}])}]]
      ]
      [:> ui/Col {:xs 24 :xl 9} [simulate-card st]]]
     [:> ui/Row {:gutter [16 16] :align "top"}
      [:> ui/Col {:xs 24 :xl 12} [column-card st meta]]
      [:> ui/Col {:xs 24 :xl 12}
       [:> ui/Card {:title "指标授权" :class "grant-card"}
        [:> ui/Paragraph {:type "secondary"} "角色能问哪些指标: * 全部, metric.xxx 单个指标, tag:标签 一组指标; deny 优先。"]
        [:> ui/Flex {:gap 8 :wrap true :class "toolbar"}
         [:> ui/Select {:aria-label "授权角色" :placeholder "角色" :style {:width 140} :value (:role grant)
                        :options (clj->js (for [rl roles] {:value (:code rl) :label (:name rl)})) :onChange #(rf/dispatch [::a/edit-grant :role %])}]
         [:> ui/Select {:aria-label "授权范围" :placeholder "* / 指标 / tag:标签" :style {:width 260} :showSearch true :value (clj->js (if-let [x (:selector grant)] [x] []))
                        :mode "tags" :maxCount 1
                        :options (clj->js (concat [{:value "*" :label "* 全部指标"}]
                                                  (for [m (:metrics meta)] {:value (:ref m) :label (str (:label m) " · " (:ref m))})))
                        :onChange #(rf/dispatch [::a/edit-grant :selector (last (js->clj %))])}]
         [:> ui/Select {:aria-label "授权效果" :style {:width 100} :value (or (:effect grant) "allow") :options (opts [["allow" "允许"] ["deny" "禁止"]])
                        :onChange #(rf/dispatch [::a/edit-grant :effect %])}]
         [:> ui/Button {:icon (ui/i :plus) :disabled (not (and (:role grant) (:selector grant))) :onClick #(rf/dispatch [::a/add-metric-grant])} "添加"]]
        [:> ui/Table
         {:rowKey "id" :size "small" :pagination false
          :dataSource (clj->js (map #(select-keys % [:id]) metric_grants))
          :columns (clj->js [{:title "角色" :key "r" :render (fn [_ r] (let [c (:role (grec r))] (rcode c c)))}
                             {:title "范围" :key "s" :render (fn [_ r] (ui/el [:code (:selector (grec r))]))}
                             {:title "效果" :key "e" :width 80 :render (fn [_ r] (ui/el (if (= "deny" (:effect (grec r))) [:> ui/Tag {:color "red"} "禁止"] [:> ui/Tag {:color "green"} "允许"])))}
                             {:title "" :key "act" :width 50
                              :render (fn [_ r] (ui/el [:> ui/Popconfirm {:title "删除这条授权?" :okText "删除" :cancelText "取消"
                                                                          :onConfirm #(rf/dispatch [::a/delete-metric-grant (:id (grec r))])}
                                                        [:> ui/Button {:type "text" :danger true :size "small" :icon (ui/i :delete) :aria-label "删除授权"}]]))}])}]]]
]
     [:> ui/Card {:title "数据源授权" :class "datasource-grant-card"}
        [:p.datasource-grant-hint "勾选角色可访问的数据源。数据源较多时，可横向滚动查看。"]
        [:> ui/Table
         {:rowKey "code" :size "small" :pagination false
          :scroll #js {:x (+ 140 (* 168 (count datasources)))}
          :dataSource (clj->js (map #(select-keys % [:code :name]) roles))
          :columns (clj->js (concat [{:title "角色" :key "r" :width 140 :fixed "left"
                                      :render (fn [_ r] (ui/el [:span.datasource-grant-role (gobj/get r "name")]))}]
                                    (for [d datasources]
                                      {:title (ui/el [:div.datasource-grant-heading
                                                      [:span (:name d)]
                                                      [:span.datasource-grant-code (:code d)]])
                                       :key (:code d) :width 168 :align "center"
                                       :render (fn [_ r] (let [role (gobj/get r "code")]
                                                           (ui/el [:> ui/Checkbox {:checked (contains? granted [role (:code d)])
                                                                                   :aria-label (str (gobj/get r "name") " 可访问 " (:name d))
                                                                                   :onChange #(rf/dispatch [::a/datasource-grant role (:code d) (.. % -target -checked)])}])))})))}]]
     [policy-modal st]]))

;; ================================================================ 审计日志
(def action-color {"ask" "blue" "plan" "geekblue" "sql" "cyan" "model" "purple" "release" "purple" "datasource" "orange"
                   "policy" "red" "user" "red" "role" "red" "login" "default" "eval" "green" "term" "gold" "feedback" "gold"
                   "semantic" "purple" "run" "default" "kb" "lime"})

(defn action-options
  "动作下拉: 带层级的动作先给出前缀 (x.* 同时匹配 x 本身), 再列出其余具体动作; 值不重复。"
  [actions]
  (let [prefixes (sort (distinct (keep #(when (str/includes? % ".") (first (str/split % #"\."))) actions)))
        ps (set prefixes)]
    (concat (for [p prefixes] {:value p :label (str p ".*")})
            (for [x actions :when (not (ps x))] {:value x :label x}))))

(defn- object-link
  "审计对象: 问答 → 打开追溯; 版本 → 版本与发布页; 其余显示类型与 id。"
  [{:keys [object_type object_id]}]
  (let [text (str object_type (when object_id (str " " object_id)))]
    (cond
      (and (= "query_run" object_type) object_id)
      [:a.mono-sm {:role "button" :title "查看问答追溯" :on-click #(rf/dispatch [:hongchuang.askdata.trace/open object_id])} text]
      (= "model_release" object_type)
      [:a.mono-sm {:role "button" :on-click #(rf/dispatch [:hongchuang.askdata.events/navigate :releases {}])} text]
      :else [:span.mono-sm text])))

(defn- brief [detail]
  (let [s (js/JSON.stringify (clj->js detail))]
    (when (and s (not= "{}" s) (not= "null" s)) (if (> (count s) 160) (str (subs s 0 160) "…") s))))

(defn- audit-timeline [items]
  [:div.audit-timeline
   (for [xs (partition-by #(subs (str (fmt/datetime (:at %))) 0 10) items)
         :let [day (subs (str (fmt/datetime (:at (first xs)))) 0 10)]]
     ^{:key day}
     [:div.tl-day
      [:div.tl-date day]
      [:> ui/Timeline
       {:items (clj->js
                (for [x xs :let [p (first (str/split (:action x) #"\."))]]
                  {:key (:id x)
                   :color (case (action-color p) "red" "red" "green" "green" ("purple" "geekblue" "blue") "blue" "gray")
                   :content (ui/el [:div.tl-item
                                     [:span.tl-time (subs (str (fmt/datetime (:at x))) 11)]
                                     [:b (or (:actor x) "系统")] " "
                                     [:span (t/action-name (:action x))] " "
                                     [object-link x]
                                     (when-let [b (brief (:detail x))] [:div.tl-detail.mono-sm b])])}))}]])])

(defn audit-page []
  (let [{:keys [items total actions loading? page view] flt :filter} @(rf/subscribe [::a/state :audit])
        users (:items @(rf/subscribe [::a/state :users]))
        aby (by :id items) rec #(get aby (gobj/get % "id"))
        timeline? (= "timeline" view)]
    [:div.page
     [:> ui/Card {:title (ui/el [:span "审计日志 " [:> ui/Text {:type "secondary"} (str total " 条")]])
                  :extra (ui/el [:> ui/Segmented {:aria-label "审计视图" :value (if timeline? "timeline" "table")
                                                  :options (clj->js [{:value "table" :label "表格"} {:value "timeline" :label "时间线"}])
                                                  :onChange #(rf/dispatch [::a/audit-view %])}])}
      [:> ui/Flex {:gap 8 :wrap true :class "toolbar"}
       [:> ui/Select {:aria-label "动作" :allowClear true :placeholder "全部动作" :style {:width 200} :value (:action flt) :showSearch true :optionFilterProp "label"
                      :options (clj->js (action-options actions))
                      :onChange #(rf/dispatch [::a/audit-filter :action %])}]
       (when (seq users)
         [:> ui/Select {:aria-label "操作人" :allowClear true :placeholder "全部操作人" :style {:width 180} :value (:actor_id flt)
                        :options (clj->js (for [u users] {:value (:id u) :label (:display_name u)}))
                        :onChange #(rf/dispatch [::a/audit-filter :actor_id %])}])
       [:> ui/RangePicker {:aria-label "时间范围"
                           ;; 按浏览器本地时区取整天: [起始日 00:00, 结束日次日 00:00)
                           :onChange (fn [ds _] (rf/dispatch [::a/audit-filter :range
                                                              (when-let [[f t] (some-> ds array-seq)]
                                                                (when (and f t)
                                                                  [(.toISOString (.toDate (.startOf f "day")))
                                                                   (.toISOString (.toDate (.add (.startOf t "day") 1 "day")))]))]))}]
       [:> ui/Search {:aria-label "对象 ID" :allowClear true :placeholder "对象 ID (如 run_…)" :style {:width 240}
                      :onSearch #(rf/dispatch [::a/audit-filter :object_id %])}]]
      (if timeline?
        [:<>
         (if loading? [:div.diff-loading [:> ui/Spin]] [audit-timeline items])
         [:> ui/Pagination {:current (or page 1) :pageSize 30 :total total :showSizeChanger false :align "end"
                            :onChange #(rf/dispatch [::a/load-audit %])}]]
        [:> ui/Table
         {:rowKey "id" :size "small" :loading (boolean loading?)
          :pagination {:current (or page 1) :pageSize 30 :total total :showSizeChanger false :onChange #(rf/dispatch [::a/load-audit %])}
          :dataSource (clj->js (map #(select-keys % [:id]) items))
          :expandable #js {:expandedRowRender (fn [r] (ui/el [:pre.sql (js/JSON.stringify (clj->js (:detail (rec r))) nil 2)]))}
          :columns
          (clj->js
           [{:title "时间" :key "at" :width 150 :render (fn [_ r] (fmt/datetime (:at (rec r))))}
            {:title "操作人" :key "actor" :width 170 :render (fn [_ r] (or (:actor (rec r)) "系统"))}
            {:title "动作" :key "action" :width 210
             :render (fn [_ r] (let [x (:action (rec r))]
                                 (ui/el [:> ui/Tooltip {:title x}
                                         [:> ui/Tag {:color (action-color (first (str/split x #"\.")) "default")} (t/action-name x)]])))}
            {:title "对象" :key "obj" :width 250 :render (fn [_ r] (ui/el [object-link (rec r)]))}
            {:title "明细" :key "detail" :ellipsis true :render (fn [_ r] (ui/el [:span.mono-sm (js/JSON.stringify (clj->js (:detail (rec r))))]))}])}])]]))

;; ================================================================ 问数运营
(def run-status {"failed" ["error" "失败"] "rejected" ["warning" "拒答"] "clarified" ["processing" "澄清"] "succeeded" ["success" "成功"]})

(defn- case-modal [{:keys [modal saving?]}]
  (let [{:keys [form error]} modal
        meta @(rf/subscribe [::ms/meta])]
    (when (:open? modal)
      [:> ui/Modal {:open true :title "加为验收用例" :width 600 :destroyOnHidden true :okText "添加" :cancelText "取消"
                    :confirmLoading (boolean saving?) :onOk #(rf/dispatch [::a/case-from-run]) :onCancel #(rf/dispatch [::a/close-modal :runs])}
       [:> ui/Paragraph {} [:b (:question form)] [:> ui/Text {:type "secondary"} (str " · " (:user form))]]
       [:> ui/Form {:layout "vertical" :requiredMark false}
        [:> ui/Row {:gutter 12}
         [:> ui/Col {:span 8}
          [:> ui/FormItem {:label "用例编号" :htmlFor "c-code"}
           [:> ui/Input {:id "c-code" :class "mono" :value (:code form) :onChange #(sync! [::a/edit-modal :runs [:code] (.. % -target -value)])}]]]
         [:> ui/Col {:span 16}
          [:> ui/FormItem {:label "期望意图"}
           [:> ui/Select {:value (:expect_intent form) :onChange #(sync! [::a/edit-modal :runs [:expect_intent] %])
                          :options (opts [["metric_query" "指标查询"] ["detail_query" "明细查询"] ["clarify" "应该澄清"] ["reject" "应该拒答"]])}]]]]
        (when (#{"metric_query" "detail_query"} (:expect_intent form))
          [:> ui/FormItem {:label "期望的指标" :htmlFor "c-metrics" :extra "评测时检查计划里的指标是否就是这些"}
           [:> ui/Select {:id "c-metrics" :mode "multiple" :optionFilterProp "label" :value (clj->js (or (:expect_metrics form) []))
                          :options (clj->js (for [m (:metrics meta)] {:value (:ref m) :label (str (:label m) " · " (:ref m))}))
                          :onChange #(sync! [::a/edit-modal :runs [:expect_metrics] (js->clj %)])}]])
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]])))

(defn group-runs
  "相同的问题 (同一结论) 合并成一行, 显示次数与提问人; 差评各自保留 (每条有自己的原因与处理状态)。"
  [items]
  (->> items
       (group-by (fn [x] (if (= -1 (:rating x)) [:run (:id x)] [(:question x) (:status x) (:reason x)])))
       vals
       (map (fn [xs] (assoc (first xs) :times (count xs) :askers (vec (distinct (map :display_name xs))))))
       (sort-by :created_at #(compare %2 %1))
       vec))

(defn runs-page []
  (let [{:keys [items loading?] flt :filter :as st} @(rf/subscribe [::a/state :runs])
        f (merge {:kind "all" :days 30 :merge true} flt)
        rows (if (:merge f) (group-runs items) items)
        rby (by :id rows) rec #(get rby (gobj/get % "id"))
        can-term? (some #{"model.edit"} (:permissions @(rf/subscribe [::subs/user])))]
    [:div.page
     [:> ui/Card {:title (ui/el [:span "问数运营 " [:> ui/Text {:type "secondary"} (str (count rows) " 个问题 · " (count items) " 次")]])}
      [:> ui/Paragraph {:type "secondary"}
       "失败、拒答、澄清与差评的问题。看一眼原因: 词典里缺说法的点 “补同义词” (到同义词页测试链接, 把没识别的说法加进词典); 值得长期守住的加为验收用例。评测产生的问答不在这里。"]
      [:> ui/Flex {:gap 12 :wrap true :align "center" :class "toolbar"}
       [:> ui/Segmented {:value (:kind f) :onChange #(rf/dispatch [::a/runs-filter :kind %])
                         :options (clj->js [{:value "all" :label "全部"} {:value "failed" :label "失败"} {:value "rejected" :label "拒答"}
                                            {:value "clarified" :label "澄清"} {:value "disliked" :label "差评"}])}]
       [:> ui/Select {:aria-label "时间范围" :style {:width 110} :value (:days f) :onChange #(rf/dispatch [::a/runs-filter :days %])
                      :options (opts [[7 "近 7 天"] [30 "近 30 天"] [90 "近 90 天"]])}]
       [:label.switch-label [:> ui/Switch {:size "small" :checked (boolean (:merge f)) :aria-label "合并相同问题"
                                           :onChange #(rf/dispatch [::a/runs-filter :merge %])}]
        " 合并相同问题"]
       [:label.switch-label [:> ui/Switch {:size "small" :checked (boolean (:open_only f)) :aria-label "只看未处理的差评"
                                           :onChange #(rf/dispatch [::a/runs-filter :open_only %])}]
        " 只看未处理的差评"]]
      [:> ui/Table
       {:rowKey "id" :size "middle" :loading (boolean loading?) :pagination {:pageSize 20 :hideOnSinglePage true}
        :dataSource (clj->js (map #(select-keys % [:id]) rows))
        :locale #js {:emptyText (ui/el [:> ui/Blank {:description "没有需要处理的问题"}])}
        :columns
        (clj->js
         [{:title "最近一次" :key "at" :width 140 :render (fn [_ r] (fmt/datetime (:created_at (rec r))))}
          {:title "提问人" :key "u" :width 150
           :render (fn [_ r] (let [x (rec r)] (str/join "、" (or (not-empty (:askers x)) [(:display_name x)]))))}
          {:title "问题" :key "q"
           :render (fn [_ r] (let [x (rec r)]
                               (ui/el [:div.table-cell
                                       [:span [:a.run-q {:role "button" :title "查看问答追溯 (最近一次)"
                                                         :on-click #(rf/dispatch [:hongchuang.askdata.trace/open (:id x)])}
                                               [:b (:question x)]]
                                        (when (> (:times x 1) 1) [:> ui/Tag {:class "times-tag"} (str "× " (:times x))])]
                                       (when (:reason x) [:span.cell-sub (:reason x)])
                                       (when (= -1 (:rating x))
                                         [:span.cell-sub.dislike (str "差评" (when (seq (:reasons x)) (str ": " (str/join "、" (:reasons x))))
                                                                      (when (:comment x) (str " · " (:comment x)))
                                                                      (when (and (:review_status x) (not= "open" (:review_status x))) (str " · 已" (if (= "dismissed" (:review_status x)) "忽略" "处理"))))])])))}
          {:title "状态" :key "s" :width 80
           :render (fn [_ r] (let [[b t] (run-status (:status (rec r)) ["default" (:status (rec r))])] (ui/el [:> ui/Badge {:status b :text t}])))}
          {:title "" :key "act" :width 250
           :render (fn [_ r]
                     (let [x (rec r)]
                       (ui/el [:> ui/Space {:size 2 :wrap true}
                               (when can-term?
                                 [:> ui/Tooltip {:title "到同义词页测试这句的链接, 把没识别的说法加为同义词"}
                                  [:> ui/Button {:size "small" :onClick #(rf/dispatch [::a/check-terms (:question x)])} "补同义词"]])
                               [:> ui/Button {:size "small"
                                              :onClick #(rf/dispatch [::a/open-modal :runs {:form {:run_id (:id x) :question (:question x) :user (:display_name x)
                                                                                                   :code (str "OPS-" (subs (:id x) (- (count (:id x)) 6)))
                                                                                                   :expect_intent "metric_query" :expect_metrics []}}])}
                                "加为验收用例"]
                               (when (and (= -1 (:rating x)) (contains? #{nil "open"} (:review_status x)))
                                 [:> ui/Button {:size "small" :type "text" :onClick #(rf/dispatch [::a/review (:id x) "accepted"])} "已处理"])
                               (when (and (= -1 (:rating x)) (contains? #{nil "open"} (:review_status x)))
                                 [:> ui/Button {:size "small" :type "text" :onClick #(rf/dispatch [::a/review (:id x) "dismissed"])} "忽略"])])))}])}]]
     [case-modal st]]))
