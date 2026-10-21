(ns hongchuang.askdata.web.sse
  "Server-Sent Events 响应 (ADR-009)。

  handler 返回一个 InputStream 作为 body, 后台线程按事件写入并逐条 flush;
  事件带自增 seq, 便于前端断线续传。"
  (:require
   [clojure.tools.logging :as log]
   [jsonista.core :as json])
  (:import
   (java.io PipedInputStream PipedOutputStream OutputStreamWriter)
   (java.nio.charset StandardCharsets)))

(defn format-event ^String [seq-no event data]
  (str "id: " seq-no "\n"
       "event: " (name event) "\n"
       "data: " (json/write-value-as-string data) "\n\n"))

(defn stream
  "producer: (fn [emit!]) 在后台线程中调用 emit! (event data)。"
  [producer]
  (let [in  (PipedInputStream. 65536)
        out (PipedOutputStream. in)
        w   (OutputStreamWriter. out StandardCharsets/UTF_8)
        n   (atom 0)
        emit! (fn [event data]
                (locking w
                  (.write w (format-event (swap! n inc) event data))
                  (.flush w)))]
    (future
      (try
        (producer emit!)
        (catch Throwable e
          (log/error e "SSE producer 失败")
          (try (emit! :error {:code "internal" :message (ex-message e)}) (catch Throwable _)))
        (finally
          (try (.close w) (catch Throwable _)))))
    {:status  200
     :headers {"Content-Type"      "text/event-stream; charset=utf-8"
               "Cache-Control"     "no-cache"
               "X-Accel-Buffering" "no"}
     :body    in}))
