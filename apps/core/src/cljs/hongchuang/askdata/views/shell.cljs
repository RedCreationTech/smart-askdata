(ns hongchuang.askdata.views.shell
  "应用外壳: antd ConfigProvider + Layout (侧边菜单 / 顶栏 / 内容), 登录页, 路由分发。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.model.subs :as ms]
   [hongchuang.askdata.router :as router]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.admin :as admin]
   [hongchuang.askdata.views.ask :as ask]
   [hongchuang.askdata.views.datasets :as datasets]
   [hongchuang.askdata.views.ddl :as ddl]
   [hongchuang.askdata.views.evaluation :as evaluation]
   [hongchuang.askdata.views.federation :as federation]
   [hongchuang.askdata.views.graph :as graph]
   [hongchuang.askdata.views.guide :as guide]
   [hongchuang.askdata.views.graphmine :as graphmine]
   [hongchuang.askdata.views.kb :as kb]
   [hongchuang.askdata.views.labels :as labels]
   [hongchuang.askdata.views.model :as model]
   [hongchuang.askdata.views.ontology :as ontology]
   [hongchuang.askdata.views.parse :as parse]
   [hongchuang.askdata.views.pipelines :as pipelines]   [hongchuang.askdata.views.sources :as sources]
   [hongchuang.askdata.views.terms :as terms]
   [hongchuang.askdata.views.trace :as trace]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- brand [collapsed?]
  [:div.brand
   [:span.brand-mark "问"]
   (when-not collapsed? [:span.brand-name "红创智能问数"])])

;; ---------------------------------------------------------------- 登录
(defn login-page []
  (let [form (r/atom {:username "" :password ""})]
    (fn []
      (let [err @(rf/subscribe [::subs/login-error])
            submit #(rf/dispatch [::ev/login (:username @form) (:password @form)])]
        [:div.login
         [:div.login-side
          [brand false]
          [:h1 "用业务语言问数据"]
          [:p "统一的指标口径 · 可追溯的 SQL · 行级数据权限"]]
         [:div.login-main
          [:> ui/Card {:class "login-card"}
           [:> ui/Title {:level 3} "登录"]
           [:> ui/Text {:type "secondary"} "红创智能问数 · 企业语义数据助手"]
           [:> ui/Form {:layout "vertical" :class "login-form" :onFinish submit :requiredMark false}
            [:> ui/FormItem {:label "用户名" :htmlFor "login-username"}
             [:> ui/Input {:id "login-username" :size "large" :prefix (ui/i :user) :autoComplete "username"
                           :value (:username @form) :onChange #(do (swap! form assoc :username (.. % -target -value)) (r/flush))}]]
            [:> ui/FormItem {:label "密码" :htmlFor "login-password"}
             [:> ui/Password {:id "login-password" :size "large" :prefix (ui/i :lock) :autoComplete "current-password"
                              :value (:password @form) :onChange #(do (swap! form assoc :password (.. % -target -value)) (r/flush))}]]
            (when err [:> ui/Alert {:type "error" :showIcon true :title err :class "login-error"}])
            [:> ui/Button {:type "primary" :htmlType "submit" :size "large" :block true} "登录"]]
           [:> ui/Divider {:plain true} "Demo 账号"]
           [:> ui/Text {:type "secondary" :class "login-hint"}
            "admin 管理员 · lisi 数据建模师 · zhangwei 华东销售代表 · qa_wang 质量经理, 密码均为 demo123"]]]]))))

;; ---------------------------------------------------------------- 侧边菜单 / 顶栏
(def pages
  {:ask {:label "智能问数" :icon :ask}
   :sources {:label "数据源" :icon :source :group "数据接入"}
   :ddl {:label "智能建表" :icon :build :group "数据接入"}
   :parse {:label "多模态解析" :icon :file :group "数据接入"}
   :federation {:label "联邦视图" :icon :link :group "数据接入"}
   :guide {:label "跨源向导" :icon :swap :group "数据接入"}
   :pipelines {:label "编排与 API" :icon :flow :group "数据接入"}   :graphmine {:label "图关系挖掘" :icon :cluster :group "语义模型"}
   :kb {:label "知识库" :icon :book :group "数据接入"}
   :datasets {:label "数据集与关系" :icon :dataset :group "语义模型"}
   :ontology {:label "动态业务本体" :icon :cluster :group "语义模型"}
   :metrics {:label "指标" :icon :metric :group "语义模型"}
   :terms {:label "同义词" :icon :term :group "语义模型"}
   :eval {:label "评测" :icon :experiment :group "质量与管理"}
   :runs {:label "问数运营" :icon :fund :group "质量与管理"}
   :users {:label "用户与角色" :icon :team :group "质量与管理"}
   :policies {:label "数据权限" :icon :safety :group "质量与管理"}
   :audit {:label "审计日志" :icon :audit :group "质量与管理"}
   :graph {:label "知识图谱" :icon :graph :group "语义模型"}
   :releases {:label "版本与发布" :icon :release :group "语义模型"}})

(defn- menu-items [perms]
  (let [item (fn [k] {:key (name k) :icon (ui/i (get-in pages [k :icon])) :label (get-in pages [k :label])})
        data-pages (filter #(router/allowed? perms %) [:sources :ddl :parse :federation :guide :pipelines :kb])
        model-pages (filter #(router/allowed? perms %) [:datasets :ontology :metrics :terms :graph :graphmine :releases])
        admin-pages (filter #(router/allowed? perms %) [:eval :runs :users :policies :audit])]
    (cond-> [(item :ask)]
      (seq data-pages) (conj {:type "group" :key "data" :label "数据接入" :children (mapv item data-pages)})
      (seq model-pages) (conj {:type "group" :key "model" :label "语义模型" :children (mapv item model-pages)})
      (seq admin-pages) (conj {:type "group" :key "admin" :label "质量与管理" :children (mapv item admin-pages)}))))

(defn sider []
  (let [{:keys [name]} @(rf/subscribe [::subs/route])
        user @(rf/subscribe [::subs/user])
        collapsed? @(rf/subscribe [::subs/sider-collapsed?])]
    [:> ui/Sider {:collapsible true :collapsed collapsed? :width 208 :collapsedWidth 64
                  :style {:position "sticky" :top 0 :height "100vh" :overflow "auto"}
                  :onCollapse #(rf/dispatch [::ev/toggle-sider])}
     [brand collapsed?]
     [:> ui/Menu {:theme "dark" :mode "inline" :aria-label "主导航"
                  :selectedKeys #js [(clojure.core/name (router/section name name))]
                  :items (clj->js (menu-items (:permissions user)))
                  :onClick #(rf/dispatch [::ev/navigate (keyword (.-key %)) {}])}]]))

(defn- page-title [{:keys [name params]}]
  (case name
    :metric (if (= "new" (:ref params)) "新建指标" "指标详情")
    :source "数据源详情"
    (get-in pages [name :label] "智能问数")))

(defn header []
  (let [route @(rf/subscribe [::subs/route])
        user @(rf/subscribe [::subs/user])
        active @(rf/subscribe [::ms/active-release])
        group (get-in pages [(router/section (:name route) (:name route)) :group])]
    [:> ui/Header {:class "app-header"}
     [:> ui/Breadcrumb {:items (clj->js (cond-> []
                                          group (conj {:title group})
                                          (= :metric (:name route)) (conj {:title "指标"})
                                          (= :source (:name route)) (conj {:title "数据源"})
                                          true (conj {:title (page-title route)})))}]
     [:span.grow]
     [:> ui/Space {:size 16}
      (when active
        [:> ui/Tooltip {:title "问数当前使用的语义模型版本"}
         [:> ui/Tag {:icon (ui/i :release) :color "processing" :class "release-tag"
                     :onClick #(rf/dispatch [::ev/navigate :releases {}])}
          "生效版本 " (:version_label active)]])
      [:> ui/Dropdown {:trigger #js ["click"]
                       :menu (clj->js {:items [{:key "who" :disabled true
                                                :label (str (:display_name user) " · " (str/join "、" (:roles user)))}
                                               {:type "divider"}
                                               {:key "logout" :icon (ui/i :logout) :label "退出登录"}]
                                       :onClick (fn [e] (when (= "logout" (.-key e)) (rf/dispatch [::ev/logout])))})}
       [:button.user-btn {:aria-label "用户菜单"}
        [:> ui/Avatar {:size "small" :class "avatar"} (clojure.core/subs (or (:display_name user) "?") 0 1)]
        [:span (:display_name user)]]]]]))

(defn forbidden []
  [:> ui/Result {:status "403" :title "没有访问该页面的权限" :subTitle "该页面需要数据建模师或管理员角色。"
                 :extra (ui/el [:> ui/Button {:type "primary" :onClick #(rf/dispatch [::ev/navigate :ask {}])} "返回问数"])}])

(defn app []
  (let [{:keys [name params] :as route} @(rf/subscribe [::subs/route])
        allowed? @(rf/subscribe [::subs/page-allowed? name])]
    [:> ui/Layout {:class "app"}
     [sider]
     [:> ui/Layout
      [header]
      [:> ui/Content {:class (str "content content-" (clojure.core/name (or name :ask)))}
       (cond
         (not allowed?) [forbidden]
         (= name :sources) [sources/sources-page]
         (= name :source) [sources/source-page (:id params)]
         (= name :ddl) [ddl/page]
         (= name :parse) [parse/page]
         (= name :federation) [federation/page]
         (= name :guide) [guide/page]
         (= name :pipelines) [pipelines/page]         (= name :graphmine) [graphmine/page]
         (= name :kb) [kb/kb-page]
         (= name :datasets) [datasets/datasets-page]
         (= name :ontology) [ontology/page]
         (= name :metrics) [model/metrics-page]
         (= name :terms) [terms/terms-page]
         (= name :eval) [evaluation/eval-page]
         (= name :runs) [admin/runs-page]
         (= name :users) [admin/users-page]
         (= name :policies) [admin/policies-page]
         (= name :audit) [admin/audit-page]
         (= name :metric) [model/metric-page (:ref params)]
         (= name :graph) [graph/page]
         (= name :releases) [model/releases-page]
         :else [ask/page])]]
     [model/publish-modal]
     [model/leave-modal route]
     [labels/labels-modal]
     [trace/trace-drawer]]))

(defn root []
  [:> ui/ConfigProvider {:locale ui/locale :theme ui/theme :button {:autoInsertSpace false}}
   [:> ui/App {:class "app-root"}
    [:f> ui/capture-app]
    (cond
      @(rf/subscribe [::subs/booting?]) [:div.boot [:> ui/Spin {:size "large"}]]
      @(rf/subscribe [::subs/user]) [app]
      :else [login-page])]])
