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

(defn- http-error
  "把非 2xx 响应整理成扁平的错误信息 {code message status}; 后端给了 JSON 错误体就用后端的说法。"
  [status text]
  (let [parsed (when (seq text)
                 (try (js->clj (js/JSON.parse text) :keywordize-keys true)
                      (catch :default _ nil)))
        e (:error parsed)]
    (cond-> {:code (str "http_" status)
             :message (str "请求失败 (" status ")" (when (seq text) (str ": " text)))
             :status status}
      (and (map? e) (:message e)) (assoc :code (or (:code e) (str "http_" status))
                                         :message (:message e)))))

(defn open!
  "发起请求并逐条回调 on-event; 结束或出错时回调 on-close / on-error。"
  [{:keys [url body on-event on-error on-close]}]
  (-> (js/fetch url #js {:method "POST" :credentials "same-origin"
                         :headers #js {"Content-Type" "application/json" "Accept" "text/event-stream"}
                         :body (js/JSON.stringify (clj->js body))})
      (.then (fn [resp]
               (if-not (.-ok resp)
                 (-> (.text resp)
                     (.then (fn [t] (on-error (http-error (.-status resp) t)))))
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
      (.catch (fn [e] (on-error {:code "network" :message (str "网络请求失败: " e)})))))
