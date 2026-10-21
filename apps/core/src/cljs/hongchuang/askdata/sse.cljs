(ns hongchuang.askdata.sse
  "POST + text/event-stream 客户端 (原生 EventSource 不支持 POST 请求体)。")

(defn parse-chunk
  "把缓冲区解析为完整事件; 返回 [events 剩余缓冲]。事件: {:event kw :data map :seq n}。"
  [buf]
  (let [parts (.split buf "\n\n")
        complete (butlast parts)
        rest-buf (last parts)]
    [(vec (for [block complete
                :let [lines (.split block "\n")
                      field (fn [k] (some #(when (.startsWith % (str k ": ")) (subs % (+ 2 (count k)))) lines))
                      ev (field "event")
                      data (field "data")]
                :when ev]
            {:event (keyword ev)
             :seq (some-> (field "id") js/parseInt)
             :data (when data (js->clj (js/JSON.parse data) :keywordize-keys true))}))
     rest-buf]))

(defn open!
  "发起请求并逐条回调 on-event; 结束或出错时回调 on-close / on-error。"
  [{:keys [url body on-event on-error on-close]}]
  (-> (js/fetch url #js {:method "POST" :credentials "same-origin"
                         :headers #js {"Content-Type" "application/json" "Accept" "text/event-stream"}
                         :body (js/JSON.stringify (clj->js body))})
      (.then (fn [resp]
               (if-not (.-ok resp)
                 (-> (.json resp) (.then #(on-error (js->clj % :keywordize-keys true))))
                 (let [reader (.getReader (.-body resp))
                       decoder (js/TextDecoder. "utf-8")]
                   (letfn [(pump [buf]
                             (-> (.read reader)
                                 (.then (fn [chunk]
                                          (if (.-done chunk)
                                            (when on-close (on-close))
                                            (let [[events rest-buf] (parse-chunk (str buf (.decode decoder (.-value chunk) #js {:stream true})))]
                                              (doseq [e events] (on-event e))
                                              (pump rest-buf)))))))]
                     (pump ""))))))
      (.catch (fn [e] (on-error {:error {:code "network" :message (str e)}})))))
