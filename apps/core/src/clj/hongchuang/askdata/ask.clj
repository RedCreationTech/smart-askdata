(ns hongchuang.askdata.ask
  "问数编排 (03 §2): 规划 → 审批(校验/授权/注入/签名) → 执行 → 叙述, 全程写 trace 与审计。

  事件通过 emit! 回调推送 (SSE 事件类型见 05 §2.3)。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.kb :as kb]
   [hongchuang.askdata.plan.schema :as schema]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.policy :as policy]
   [hongchuang.askdata.semantic.release :as rel]
   [jsonista.core :as json])
  (:import
   (java.time LocalDate ZoneId)
   (java.security SecureRandom)))

(def tenant-id 1)

(defn- ->json [x] (when (some? x) (json/write-value-as-string x)))

(defn- ->data [x]
  (cond
    (nil? x) nil
    (string? x) (json/read-value x json/keyword-keys-object-mapper)
    (instance? org.postgresql.util.PGobject x) (->data (.getValue ^org.postgresql.util.PGobject x))
    :else x))

(def ^:private rng (SecureRandom.))

(defn new-id [prefix]
  (let [bs (byte-array 6)]
    (.nextBytes ^SecureRandom rng bs)
    (str prefix "_" (format "%012x" (System/currentTimeMillis))
         (apply str (map #(format "%02x" (bit-and % 0xff)) bs)))))

(defn today []
  (if-let [d (not-empty (System/getenv "ASKDATA_AS_OF"))]
    (LocalDate/parse d)
    (LocalDate/now (ZoneId/of "Asia/Shanghai"))))

;; ---------------------------------------------------------------- 权限数据
(defn load-policies [query-fn tid]
  {:datasource-grants (reduce (fn [m {:keys [role datasource]}] (update m role (fnil conj #{}) datasource))
                              {} (query-fn :datasource-grants {:tenant_id tid}))
   :metric-grants     (vec (query-fn :metric-grants {:tenant_id tid}))
   :row-policies      (mapv (fn [p] (-> p
                                        (update :scope ->data)
                                        (update :exempt_roles #(set (remove str/blank? (str/split (or % "") #","))))))
                            (query-fn :row-policies {:tenant_id tid}))
   :column-policies   (vec (query-fn :column-policies {:tenant_id tid}))})

(defn load-user [query-fn user-id]
  (when-let [u (query-fn :get-user {:id user-id})]
    (let [roles (query-fn :get-user-roles {:user_id user-id})]
      (assoc u
             :attributes (->data (:attributes u))
             :roles (set (map :code roles))
             :permissions (set (mapcat #(remove str/blank? (str/split (or (:permissions %) "") #",")) roles))))))

;; ---------------------------------------------------------------- 计划补全
(defn complete-plan
  "把澄清/改口径得到的局部计划补成完整 QueryPlan。"
  [partial question release-id]
  (merge {:version "1.0" :intent "metric_query" :question question :release_id release-id
          :metrics [] :dimensions [] :time nil :filters [] :compare [] :having [] :order_by []
          :limit 100 :detail nil :clarify nil :reject nil :assumptions [] :evidence [] :confidence 1.0}
         (dissoc partial :question :release_id)
         {:question question :release_id release-id}))

(defn apply-patch
  "clarify 选项或口径标签修改: patch 中的键覆盖原计划。"
  [plan patch]
  (merge plan patch))

;; ---------------------------------------------------------------- 编排
(defn- finish! [query-fn run-id m]
  (query-fn :finish-run!
            (merge {:id run-id :tenant_id tenant-id :status "failed" :intent nil :normalized_question nil
                    :plan_raw nil :plan_approved nil :plan_hash nil :evidence nil :datasource nil
                    :sql_text nil :sql_params nil :row_count nil :truncated nil :result_preview nil
                    :answer_text nil :chart_spec nil :error nil :timings nil :llm_calls nil :doc_answer nil}
                   m)))

(defn- audit! [query-fn user action object-id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "query_run"
                     :object_id object-id :detail (->json detail) :trace_id object-id}))

(defn- elapsed [t0] (quot (- (System/nanoTime) t0) 1000000))

(defn ask!
  "执行一次问数。opts: {:conversation-id :question :parent-run-id :plan-override}。返回 run-id。
  评测 (eval) 另可指定 :release-id (默认生效版本)、:as-of (基准日)、:history ([{:question :plan}], 不经会话) 与
  :audit-tag (写入审计明细, 区分评测与真实提问)。"
  [{:keys [query-fn ai signer releases] :as deps} user {:keys [conversation-id question parent-run-id plan-override] :as opts} emit!]
  (let [run-id     (new-id "run")
        release-id (or (:release-id opts) (rel/active-id releases tenant-id))
        _          (when-not release-id (throw (ex-info "没有已发布的语义模型" {:code "release.none"})))
        model      (rel/model-of releases release-id)
        as-of      (str (or (:as-of opts) (today)))
        t0         (System/nanoTime)
        timings    (atom {})
        stage      (atom "understanding")
        trace      (atom {:llm_calls []})]
    (query-fn :insert-run! {:id run-id :tenant_id tenant-id :conversation_id conversation-id :user_id (:id user)
                            :parent_run_id parent-run-id :question question :release_id release-id :as_of as-of})
    (when conversation-id
      (query-fn :touch-conversation! {:id conversation-id :title (subs question 0 (min 24 (count question)))}))
    (audit! query-fn user "ask" run-id (cond-> {:question question} (:audit-tag opts) (merge (:audit-tag opts))))
    (emit! :run {:run_id run-id :release_id release-id :as_of as-of})
    (try
      ;; 知识库检索与规划并行 (用户改口径/选澄清选项时不检索)
      (let [kb-f (when-not plan-override (kb/search-future deps user question))]
      ;; ---- ① 规划
      (let [{:keys [plan normalized_question llm_calls] :as planned}
            (if plan-override
              {:plan (complete-plan plan-override question release-id) :normalized_question question :llm_calls []}
              (do (emit! :stage {:stage "understanding" :message "正在理解问题…"})
                  (let [history (or (:history opts)
                                    (->> (when conversation-id (query-fn :recent-plans {:conversation_id conversation-id}))
                                         reverse
                                         (keep (fn [{:keys [question plan_approved]}]
                                                 (when-let [p (:plan (->data plan_approved))] {:question question :plan p})))
                                         vec))
                        t (System/nanoTime)
                        r (ai/plan! ai {:run_id run-id :tenant_id tenant-id :release_id release-id :question question
                                        :history history :today as-of :locale "zh-CN"})]
                    (swap! timings assoc :plan_ms (elapsed t))
                    r)))
            _ (swap! trace assoc :plan_raw plan :normalized normalized_question :llm_calls (or llm_calls []))
            ;; ---- ② 审批
            _ (reset! stage "approving")
            errs (schema/validate plan #(rel/has-ref? model %))]
        (when (seq errs)
          (throw (ex-info "计划未通过校验" {:code (:code (first errs)) :errors errs})))
        ;; ---- 知识库: 按资料回答 / 拒答时附相关资料 (kb/route)
        (let [kb-r (when kb-f (try (deref kb-f 10000 nil) (catch Throwable _ nil)))
              _ (when (:ms kb-r) (swap! timings assoc :kb_search_ms (:ms kb-r)))
              defs (for [{r :ref} (:metrics plan)]
                     {:ref r :label (rel/label model r) :text (get-in model [:metrics r :definition_text])})
              kb-route (when kb-r (kb/route plan kb-r defs))
              doc (when (= :answer (:mode kb-route))
                    (reset! stage "reading")
                    (emit! :stage {:stage "reading" :message "正在查阅资料…"})
                    (let [t (System/nanoTime)
                          r (try (kb/answer! deps question kb-route)
                                 (catch Exception e (log/warn "按资料回答失败, 照常处理" run-id (ex-message e)) nil))]
                      (swap! timings assoc :kb_answer_ms (elapsed t))
                      (swap! trace update :llm_calls into (:llm_calls r))
                      r))
              related (cond (= :related (:mode kb-route)) (mapv #(kb/source-view % #{}) (:sources kb-route))
                            (and kb-route (not (:found doc))) (some->> (kb/related-of plan kb-route) (mapv #(kb/source-view % #{}))))]
        (if (:found doc)
          (let [doc-answer {:mode (:mode doc) :text (:text doc) :sources (:sources doc)}
                cited (filter :cited (:sources doc))]
            (audit! query-fn user "kb.answer" run-id {:mode (:mode doc) :planned (:intent plan)
                                                      :documents (vec (distinct (keep :document_id cited)))
                                                      :chunks (vec (keep :chunk_id cited))
                                                      :metrics (vec (keep :ref cited))})
            (emit! :answer {:text (:text doc) :doc doc-answer :highlights [] :followups []})
            (finish! query-fn run-id {:status "succeeded" :intent "doc_answer" :normalized_question normalized_question
                                      :plan_raw (->json plan) :answer_text (:text doc) :doc_answer (->json doc-answer)
                                      :timings (->json (assoc @timings :total_ms (elapsed t0)))
                                      :llm_calls (->json (:llm_calls @trace))}))
        (case (:intent plan)
          "clarify"
          (do (emit! :clarify (:clarify plan))
              (finish! query-fn run-id {:status "clarified" :intent "clarify" :plan_raw (->json plan)
                                        :normalized_question normalized_question
                                        :evidence (->json (:evidence plan)) :timings (->json @timings)
                                        :llm_calls (->json (:llm_calls @trace))}))

          "reject"
          (do (emit! :answer (cond-> {:text (get-in plan [:reject :message]) :reject (:reject plan) :highlights []
                                      :followups (get-in plan [:reject :suggestions] [])}
                               (seq related) (assoc :related related)))
              (audit! query-fn user "plan.reject" run-id (:reject plan))
              (finish! query-fn run-id {:status "rejected" :intent "reject" :plan_raw (->json plan)
                                        :normalized_question normalized_question
                                        :answer_text (get-in plan [:reject :message]) :timings (->json @timings)
                                        :llm_calls (->json (:llm_calls @trace))
                                        :doc_answer (when (seq related) (->json {:mode "related" :sources related}))}))

          ;; metric_query / detail_query
          (let [t (System/nanoTime)
                policies (load-policies query-fn tenant-id)
                decision (policy/approve model user policies plan)]
            (if (= :denied (:decision decision))
              (let [reject {:reason "policy_denied" :message (:message decision) :suggestions []}]
                (audit! query-fn user "plan.deny" run-id {:rule (:rule decision) :message (:message decision)})
                (emit! :answer {:text (:message decision) :reject reject :highlights [] :followups []})
                (finish! query-fn run-id {:status "rejected" :intent (:intent plan) :plan_raw (->json plan)
                                          :normalized_question normalized_question
                                          :answer_text (:message decision) :timings (->json @timings)
                                          :llm_calls (->json (:llm_calls @trace))}))
              (let [approved {:run_id run-id :as_of as-of :user_id (:id user) :release_id release-id
                              :injected_filters (:injected decision) :column_masks (:column_masks decision [])
                              :datasource_ids [] :plan_hash (sign/plan-hash plan)}
                    approved-plan {:plan plan :approved approved}
                    signed (sign/sign signer approved-plan)]
                (swap! timings assoc :approve_ms (elapsed t))
                (audit! query-fn user "plan.approve" run-id (cond-> {:plan_hash (:plan_hash approved)
                                                                     :injected (:injected decision)}
                                                              (seq (:column_masks decision)) (assoc :column_masks (:column_masks decision))))
                (emit! :plan {:plan plan :assumptions (:assumptions plan) :evidence (:evidence plan)
                              :injected_filters_summary (policy/access-summary model decision)
                              :labels (into {} (for [[_ r] (schema/plan-refs plan)] [r (rel/label model r)]))
                              :definitions (into {} (for [{r :ref} (:metrics plan)]
                                                      [r (get-in model [:metrics r :definition_text])]))
                              :normalized_question normalized_question})
                ;; ---- ③④ 编译 + Guard + 执行
                (reset! stage "querying")
                (let [ds (first (:datasources decision))]
                  (emit! :stage {:stage "querying"
                                 :message (str "正在查询" (get-in model [:datasources ds :name] "数据源") "…")}))
                (let [t (System/nanoTime)
                      ex (ai/execute! ai signed)
                      _ (swap! timings assoc :exec_ms (elapsed t))
                      _ (audit! query-fn user "sql.execute" run-id {:datasource (:datasource ex) :row_count (:row_count ex)})
                      result (select-keys ex [:columns :rows :row_count :truncated :warnings :windows])]
                  (when (contains? (:permissions user) "sql.view")
                    (emit! :sql {:sql (:sql ex) :params (:params ex)
                                 :datasource {:code (:datasource ex)
                                              :name (get-in model [:datasources (:datasource ex) :name])}}))
                  (emit! :result result)
                  ;; ---- ⑤ 叙述
                  (reset! stage "analyzing")
                  (emit! :stage {:stage "analyzing" :message "正在分析结果…"})
                  (let [t (System/nanoTime)
                        narr (ai/narrate! ai {:run_id run-id :release_id release-id :question question
                                              :plan plan :result result})
                        _ (swap! timings assoc :narrate_ms (elapsed t))]
                    (swap! trace update :llm_calls into (:llm_calls narr))
                    (when (:chart narr) (emit! :chart (:chart narr)))
                    (emit! :answer (select-keys narr [:text :highlights :followups]))
                    (finish! query-fn run-id
                             {:status "succeeded" :intent (:intent plan) :normalized_question normalized_question
                              :plan_raw (->json plan) :plan_approved (->json approved-plan)
                              :plan_hash (:plan_hash approved) :evidence (->json (:evidence plan))
                              :datasource (:datasource ex) :sql_text (:sql ex) :sql_params (->json (:params ex))
                              :row_count (:row_count ex) :truncated (:truncated ex)
                              :result_preview (->json (update result :rows #(vec (take 200 %))))
                              :answer_text (:text narr) :chart_spec (->json (:chart narr))
                              :timings (->json (assoc @timings :total_ms (elapsed t0)))
                              :llm_calls (->json (:llm_calls @trace))})))))))))))
      (catch Exception e
        (let [{:keys [code errors]} (ex-data e)]
          (log/warn e "问数失败" run-id)
          (emit! :error {:code (or code "internal") :message (ex-message e) :stage @stage :errors errors})
          (finish! query-fn run-id {:status "failed" :error (->json {:code (or code "internal") :message (ex-message e)
                                                                     :stage @stage})
                                    :plan_raw (->json (:plan_raw @trace))
                                    :timings (->json @timings) :llm_calls (->json (:llm_calls @trace))}))))
    (emit! :done {:status "done" :run_id run-id :timings (assoc @timings :total_ms (elapsed t0))})
    run-id))
