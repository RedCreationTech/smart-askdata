(ns hongchuang.askdata.env
  (:require
    [clojure.tools.logging :as log]
    [hongchuang.askdata.dev-middleware :refer [wrap-dev]]))

(def defaults
  {:init       (fn []
                 (log/info "\n-=[askdata starting using the development or test profile]=-"))
   :start      (fn []
                 (log/info "\n-=[askdata started successfully using the development or test profile]=-"))
   :stop       (fn []
                 (log/info "\n-=[askdata has shut down successfully]=-"))
   :middleware wrap-dev
   :opts       {:profile       :dev}})
