(ns hongchuang.askdata.run
  "答案卡片状态机: (apply-event run event data) → run。纯函数, 用录制的 SSE 事件序列回放测试。")

(defn new-run [tmp-id question]
  {:id tmp-id :question question :status :understanding :stage-message "正在理解问题…"})

(def terminal #{:clarify :rejected :error})

(defn apply-event [run event data]
  (case event
    :run     (assoc run :id (:run_id data) :release-id (:release_id data) :as-of (:as_of data))
    :stage   (cond-> (assoc run :stage-message (:message data))
               (not (terminal (:status run))) (assoc :status (keyword (:stage data))))
    :plan    (assoc run :status :planned :plan (:plan data) :assumptions (:assumptions data)
                    :evidence (:evidence data) :labels (:labels data) :definitions (:definitions data)
                    :injected-summary (:injected_filters_summary data)
                    :normalized-question (:normalized_question data))
    :sql     (assoc run :sql data)
    :result  (assoc run :result data :status :result)
    :chart   (assoc run :chart data)
    :answer  (cond-> (assoc run :answer data)
               (:reject data) (assoc :status :rejected)
               (not (:reject data)) (assoc :status :answering))
    :clarify (assoc run :clarify data :status :clarify)
    :error   (assoc run :error data :status :error)
    :done    (cond-> (assoc run :timings (:timings data))
               (not (terminal (:status run))) (assoc :status :done))
    run))

(defn from-stored
  "从 /conversations/:id/runs 的记录还原卡片 (历史对话)。doc_answer: 按资料回答 {mode text sources}, 或拒答时附的相关资料 {mode related}。"
  [r]
  (let [status (case (:status r)
                 "succeeded" :done "clarified" :clarify "rejected" :rejected "failed" :error :done)
        doc (:doc_answer r)
        related? (= "related" (:mode doc))]
    (cond-> {:id (:id r) :question (:question r) :status status :plan (:plan r)
             :result (:result_preview r) :chart (:chart_spec r) :answer {:text (:answer_text r)}}
      (and doc (not related?)) (assoc-in [:answer :doc] doc)
      (and doc related?) (assoc-in [:answer :related] (:sources doc))
      (= "rejected" (:status r)) (assoc-in [:answer :reject] {:reason "stored"})
      (:error r) (assoc :error (:error r)))))

(defn cite-parts
  "按资料回答的文字 → 片段: 字符串或 [:cite n] (出处标记 [n])。"
  [text]
  (for [[whole n] (re-seq #"\[(\d{1,2})\]|[^\[]+|\[" (str text))]
    (if n [:cite (js/parseInt n)] whole)))
