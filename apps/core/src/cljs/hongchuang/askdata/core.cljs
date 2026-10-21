(ns hongchuang.askdata.core
  "问数工作台前端入口 (re-frame + Reagent 2 / React 19)。"
  (:require
   [hongchuang.askdata.admin]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.datasets]
   [hongchuang.askdata.evaluation]
   [hongchuang.askdata.graph]
   [hongchuang.askdata.labels]
   [hongchuang.askdata.model.events]
   [hongchuang.askdata.model.subs]
   [hongchuang.askdata.router :as router]
   [hongchuang.askdata.sources]
   [hongchuang.askdata.kb]
   [hongchuang.askdata.terms]
   [hongchuang.askdata.trace]
   [hongchuang.askdata.subs]
   [hongchuang.askdata.ui]
   [hongchuang.askdata.views.shell :as shell]
   [re-frame.core :as rf]
   [reagent.dom.client :as rdc]))

(defonce root (delay (rdc/create-root (.getElementById js/document "app"))))

(defn ^:dev/after-load mount-root []
  (rf/clear-subscription-cache!)
  (rdc/render @root [shell/root]))

(defn ^:export ^:dev/once init! []
  (rf/dispatch-sync [::ev/init])
  (router/start!)
  (mount-root))
