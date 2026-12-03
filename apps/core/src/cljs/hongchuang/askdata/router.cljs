(ns hongchuang.askdata.router
  "前端路由 (06 §2, reitit-frontend)。使用 # 片段路由, 服务端只需提供首页。"
  (:require
   [re-frame.core :as rf]
   [reitit.frontend :as rtf]
   [reitit.frontend.easy :as rfe]))

(def routes
  [["/" {:name :ask}]
   ["/sources" {:name :sources}]
   ["/sources/:id" {:name :source}]
   ["/ddl" {:name :ddl}]
   ["/assets" {:name :assets}]
   ["/assets/lineage/:kind/:id" {:name :asset-lineage}]
   ["/parse" {:name :parse}]
   ["/federation" {:name :federation}]
   ["/guide" {:name :guide}]
   ["/pipelines" {:name :pipelines}] ["/pipelines/:id" {:name :pipeline}]   ["/graph-mine" {:name :graphmine}]
   ["/kb" {:name :kb}]
   ["/model/datasets" {:name :datasets}]
   ["/model/ontology" {:name :ontology}]
   ["/model/metrics" {:name :metrics}]
   ["/model/terms" {:name :terms}]
   ["/eval" {:name :eval}]
   ["/ops" {:name :runs}]
   ["/admin/users" {:name :users}]
   ["/admin/policies" {:name :policies}]
   ["/admin/audit" {:name :audit}]
   ["/model/metrics/:ref" {:name :metric}]
   ["/model/graph" {:name :graph}]
   ["/model/releases" {:name :releases}]])

(def page-perms {:sources "model.edit" :source "model.edit" :ddl "model.edit" :parse "model.edit" :kb "kb.manage" :datasets "model.edit" :terms "model.edit" :eval "eval.run"
                 :runs "eval.run" :users "policy.manage" :policies "policy.manage" :audit "audit.read"
                 :metrics "model.edit" :metric "model.edit" :ontology "model.edit" :graph "model.edit" :releases "model.edit"
                 :assets "ask" :asset-lineage "ask" :federation "ask" :graphmine "ask" :pipelines "ask" :pipeline "ask"
                 :guide "model.edit"})

(def section
  "菜单高亮用的页面分组"
  {:pipeline :pipelines :asset-lineage :assets :metric :metrics :source :sources :ddl :ddl})

(defn allowed?
  "页面需要的权限; 后端接口同样校验, 这里只决定是否显示入口。"
  [permissions page]
  (let [p (page-perms page)]
    (or (nil? p) (boolean (some #{p} permissions)))))

(defn start! []
  (rfe/start! (rtf/router routes)
              (fn [match _] (rf/dispatch [:hongchuang.askdata.events/route-changed
                                          {:name (get-in match [:data :name] :ask) :params (:path-params match)}]))
              {:use-fragment true}))

(defn href
  ([name] (rfe/href name))
  ([name params] (rfe/href name params)))

(rf/reg-fx :navigate (fn [[route params]] (rfe/push-state route params)))
