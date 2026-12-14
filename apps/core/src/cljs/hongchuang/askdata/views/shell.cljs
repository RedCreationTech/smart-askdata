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
   [hongchuang.askdata.views.assets :as assets]
   [hongchuang.askdata.views.lineage :as lineage]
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
   (when-not collapsed? [:span.brand-name "智治引擎"])])

;; ---------------------------------------------------------------- 登录
(defn login-page []
  (let [form (r/atom {:username "" :password ""})]
    (fn []
      (let [submit #(rf/dispatch [::ev/login (:username @form) (:password @form)])]
        [:div.login
         [:div.login-side
          [brand false]
          [:h1 "低代码多模态数据治理"]
          [:p "多源接入 · 智能解析 · 动态本体 · 图关系挖掘"]]
         [:div.login-main
          [:> ui/Card {:class "login-card"}
           [:> ui/Title {:level 3} "登录"]
           [:> ui/Text {:type "secondary"} "智治引擎 · 基于大模型的数据治理平台"]
           [:> ui/Form {:layout "vertical" :class "login-form" :onFinish submit :requiredMark false}
            [:> ui/FormItem {:label "用户名" :htmlFor "login-username"}
             [:> ui/Input {:id "login-username" :size "large" :prefix (ui/i :user) :autoComplete "username"
                           :value (:username @form) :onChange #(do (swap! form assoc :username (.. % -target -value)) (r/flush))}]]
            [:> ui/FormItem {:label "密码" :htmlFor "login-password"}
             [:> ui/Password {:id "login-password" :size "large" :prefix (ui/i :lock) :autoComplete "current-password"
                              :value (:password @form) :onChange #(do (swap! form assoc :password (.. % -target -value)) (r/flush))}]]
            [:> ui/Button {:type "primary" :htmlType "submit" :size "large" :block true} "登录"]]
           [:> ui/Divider {:plain true} "Demo 账号"]
           [:> ui/Text {:type "secondary" :class "login-hint"}
            "admin 管理员 · lisi 数据建模师 · zhangwei 华东销售代表 · qa_wang 质量经理, 密码均为 demo123"]]]]))))

;; ---------------------------------------------------------------- 侧边菜单 / 顶栏
(def pages
  {:ask {:label "治理成果问答" :icon :ask}
   :sources {:label "数据源" :icon :source :group "数据接入"}
   :ddl {:label "智能建库建表" :icon :build :group "数据接入"}
   :asset-lineage {:label "上下游追溯" :icon :database :group "数据治理"}
   :assets {:label "资产目录" :icon :database :group "数据治理"}
   :parse {:label "多模态解析" :icon :file :group "数据接入"}
   :federation {:label "多源逻辑视图" :icon :link :group "数据治理"}
   :guide {:label "跨源可视向导" :icon :swap :group "数据治理"}
   :pipelines {:label "治理编排与 API" :icon :flow :group "数据治理"}
   :graphmine {:label "图关系挖掘" :icon :cluster :group "本体与挖掘"}
   :kb {:label "知识库" :icon :book :group "扩展能力"}
   :datasets {:label "数据集与关系" :icon :dataset :group "本体与挖掘"}
   :ontology {:label "动态业务本体" :icon :cluster :group "本体与挖掘"}
   :metrics {:label "指标" :icon :metric :group "扩展能力"}
   :terms {:label "同义词" :icon :term :group "扩展能力"}
   :eval {:label "验收评测" :icon :experiment :group "成果应用"}
   :runs {:label "问数运营" :icon :fund :group "扩展能力"}
   :users {:label "用户与角色" :icon :team :group "系统管理"}
   :policies {:label "数据权限" :icon :safety :group "系统管理"}
   :audit {:label "审计日志" :icon :audit :group "系统管理"}
   :graph {:label "本体图谱" :icon :graph :group "本体与挖掘"}
   :releases {:label "本体版本与发布" :icon :release :group "本体与挖掘"}})

(defn- menu-items [perms]
  (let [item (fn [k] {:key (name k) :icon (ui/i (get-in pages [k :icon])) :label (get-in pages [k :label])})
        access-pages (filter #(router/allowed? perms %) [:sources :parse :ddl])
        governance-pages (filter #(router/allowed? perms %) [:assets :pipelines :federation :guide])
        ontology-pages (filter #(router/allowed? perms %) [:ontology :datasets :graph :graphmine :releases])
        ext-pages (filter #(router/allowed? perms %) [:kb :metrics :terms :runs])
        result-pages (filter #(router/allowed? perms %) [:ask :eval])
        admin-pages (filter #(router/allowed? perms %) [:users :policies :audit])
        submenu (fn [key label icon pages]
                  {:key key :label label :icon (ui/i icon) :children (mapv item pages)})]
    (cond-> []
      (seq access-pages) (conj (submenu "group-access" "数据接入" :database access-pages))
      (seq governance-pages) (conj (submenu "group-governance" "数据治理" :flow governance-pages))
      (seq ontology-pages) (conj (submenu "group-ontology" "本体与挖掘" :cluster ontology-pages))
      (seq ext-pages) (conj (submenu "group-ext" "扩展能力" :bulb ext-pages))
      (seq result-pages) (conj (submenu "group-results" "成果应用" :rocket result-pages))
      (seq admin-pages) (conj (submenu "group-admin" "系统管理" :safety admin-pages)))))

(defn sider []
  (let [{:keys [name]} @(rf/subscribe [::subs/route])
        user @(rf/subscribe [::subs/user])
        collapsed? @(rf/subscribe [::subs/sider-collapsed?])]
    [:> ui/Sider {:collapsible true :collapsed collapsed? :width 208 :collapsedWidth 64
                  :style {:position "sticky" :top 0 :height "100vh" :overflow "auto"}
                  :onCollapse #(rf/dispatch [::ev/toggle-sider])}
     [brand collapsed?]
     [:> ui/Menu {:theme "dark" :mode "inline" :aria-label "主导航"
                  :defaultOpenKeys #js ["group-access" "group-governance" "group-ontology" "group-ext" "group-results" "group-admin"]
                  :selectedKeys #js [(clojure.core/name (router/section name name))]
                  :items (clj->js (menu-items (:permissions user)))
                  :onClick #(rf/dispatch [::ev/navigate (keyword (.-key %)) {}])}]]))

(defn- page-title [{:keys [name params]}]
  (case name
    :metric (if (= "new" (:ref params)) "新建指标" "指标详情")
    :source "数据源详情"
    :pipeline "治理编排详情"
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
      (when (contains? #{:parse :sources :pipelines :pipeline :assets :graphmine} (:name route))
        [:button.screen-measure-link {:type "button"
                                      :on-click #(let [url (js/URL. (.-href js/location))]
                                                   (.set (.-searchParams url) "screenTime" "1")
                                                   (if (= (.-href url) (.-href js/location))
                                                     (.reload js/location)
                                                     (.assign js/location (.-href url))))}
         "测量本页首屏"])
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
         (= name :assets) [assets/page]
         (= name :asset-lineage) [lineage/page]
         (#{:pipelines :pipeline} name) [pipelines/page]         (= name :graphmine) [graphmine/page]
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
