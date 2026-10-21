(ns hongchuang.askdata.test-utils
  (:require
    [hongchuang.askdata.core :as core]
    [peridot.core :as p]
    [byte-streams :as bs]
    [integrant.repl.state :as state]))

(defn system-state
  []
  (or @core/system state/system))

(defn system-fixture
  "只停止本 fixture 启动的系统 (REPL 中已运行的 dev 系统不受影响), 并清空引用, 避免后续命名空间拿到已关闭的连接池。"
  []
  (fn [f]
    (let [started? (when (nil? (system-state))
                     (core/start-app {:opts {:profile :test}})
                     true)]
      (try
        (f)
        (finally
          (when started?
            (core/stop-app)
            (reset! core/system nil)))))))

(defn get-response [ctx]
  (-> ctx
      :response
      (update :body (fnil bs/to-string ""))))

(defn GET [app path params headers]
  (-> (p/session app)
      (p/request path
                 :request-method :get
                 :content-type "application/edn"
                 :headers headers
                 :params params)
      (get-response)))
