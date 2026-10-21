(ns hongchuang.askdata.core
  (:require
   [clojure.tools.logging :as log]
   [integrant.core :as ig]
   [hongchuang.askdata.config :as config]
   [hongchuang.askdata.env :refer [defaults]]

    ;; Edges
   [kit.edge.server.undertow]
   [hongchuang.askdata.web.handler]

    ;; Routes
   [hongchuang.askdata.web.routes.api] 
    [kit.edge.db.postgres] 
    [kit.edge.db.sql.conman] 
    [kit.edge.db.sql.migratus] 
    [kit.edge.http.hato] 
    [kit.edge.utils.nrepl] 
    [hongchuang.askdata.web.routes.pages]
    [hongchuang.askdata.plan.sign]
    [hongchuang.askdata.secrets]
    [hongchuang.askdata.datasource]
    [hongchuang.askdata.semantic.release]
    [hongchuang.askdata.ai.client]
    [hongchuang.askdata.semantic.workspace]
    [hongchuang.askdata.semantic.service])
  (:gen-class))

;; log uncaught exceptions in threads
(Thread/setDefaultUncaughtExceptionHandler
 (fn [thread ex]
   (log/error {:what :uncaught-exception
               :exception ex
               :where (str "Uncaught exception on" (.getName thread))})))

(defonce system (atom nil))

(defn stop-app []
  ((or (:stop defaults) (fn [])))
  (some-> (deref system) (ig/halt!)))

(defn start-app [& [params]]
  ((or (:start params) (:start defaults) (fn [])))
  (->> (config/system-config (or (:opts params) (:opts defaults) {}))
       (ig/expand)
       (ig/init)
       (reset! system)))

(defn -main [& _]
  (start-app)
  (.addShutdownHook (Runtime/getRuntime) (Thread. (fn [] (stop-app) (shutdown-agents)))))
