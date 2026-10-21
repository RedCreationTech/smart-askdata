(ns hongchuang.askdata.kb-test
  "知识库: 上传校验、后台处理 (桩 AI Plane)、可见范围、问数路由 (按资料回答 / 拒答附相关资料 / 照常)、口径建议 (askdata_test 库)。"
  (:require
   [clojure.string :as str]
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.kb :as kb]
   [hongchuang.askdata.kb.suggest :as suggest]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [jsonista.core :as json]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs])
  (:import (java.util Base64)))

(use-fixtures :once (system-fixture))

(defn- conn [] (:db.sql/connection (system-state)))
(defn- q [sql & args] (jdbc/execute! (conn) (into [sql] args) {:builder-fn rs/as-unqualified-maps}))
(defn- test-db? [] (= "askdata_test" (:db (first (q "SELECT current_database() AS db")))))
(defn- b64 [s] (.encodeToString (Base64/getEncoder) (.getBytes ^String s "UTF-8")))
(defn- thrown [f] (try (f) nil (catch clojure.lang.ExceptionInfo e (ex-data e))))

(def chunks-fixture
  [{:ordinal 1 :content "3.1 回款率\n回款率 = 当期实际回款金额 ÷ 当期应收账款金额 × 100%, 按月统计。" :metadata {:location "三、回款类指标 > 3.1 回款率"}}
   {:ordinal 2 :content "销售收入指已完成订单的不含税销售金额, 业务部门也常说“营业收入”。" :metadata {:location "2.1 销售收入"}}])

(defrecord StubAI [calls opts]
  ai/AIPlane
  (kb-parse! [_ req]
    (swap! calls conj [:parse (:file_name req)])
    (if (str/includes? (:file_name req) "坏")
      (throw (ex-info "无法读取 PDF: broken" {:code "kb.corrupt" :status 422}))
      {:chunks (:chunks opts chunks-fixture) :chars 80 :pages 3 :warnings ["测试警告"]}))
  (kb-index! [_ req] (swap! calls conj [:index req]) {:chunks 2})
  (kb-search! [_ req] (swap! calls conj [:search req]) ((:search opts) req))
  (kb-answer! [_ req] (swap! calls conj [:answer req]) ((:answer opts) req))
  (kb-extract! [_ req] (swap! calls conj [:extract req]) ((:extract opts) req))
  (plan! [_ req]
    {:plan (assoc (get (:plans opts) (:question req)) :release_id (:release_id req)) :normalized_question (:question req)
     :llm_calls []})
  (execute! [_ signed]
    (swap! calls conj [:execute])
    {:sql "SELECT 1" :params {} :datasource "erp" :row_count 1 :truncated false :warnings []
     :columns [{:name "v" :ref "metric.sales_revenue" :kind "metric" :label "销售收入"}] :rows [[1.0]]})
  (narrate! [_ _] {:text "数据回答" :highlights [] :followups [] :chart {:chart_type "kpi"} :llm_calls []}))

(defn- deps [opts]
  (let [sys (system-state)
        query-fn (:db.sql/query-fn sys)
        calls (atom [])]
    (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
    {:query-fn query-fn :db (conn) :signer (:askdata/signer sys) :releases (:askdata/releases sys)
     :ai (->StubAI calls opts) :calls calls}))

(defn- user [query-fn username]
  (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username username}))))

(defn- cleanup! []
  (q "DELETE FROM askdata.kb_document WHERE title LIKE 'kbt-%'"))

(deftest upload-validation-processing-and-visibility
  (if-not (test-db?)
    (println "跳过 kb-test: 当前不是 askdata_test 库")
    (let [{:keys [query-fn calls] :as d} (deps {})
          lisi (user query-fn "lisi")
          zhangwei (user query-fn "zhangwei")]
      (cleanup!)
      (try
        (testing "上传校验"
          (is (= "kb.legacy_format" (:code (thrown #(kb/upload! d lisi {:file_name "a.doc" :content_base64 (b64 "x")} true)))))
          (is (= "kb.unsupported" (:code (thrown #(kb/upload! d lisi {:file_name "a.exe" :content_base64 (b64 "x")} true)))))
          (is (= "kb.invalid_content" (:code (thrown #(kb/upload! d lisi {:file_name "a.txt" :content_base64 "@@@"} true)))))
          (is (= "kb.empty" (:code (thrown #(kb/upload! d lisi {:file_name "a.txt" :content_base64 ""} true)))))
          (is (= "kb.roles" (:code (thrown #(kb/upload! d lisi {:file_name "a.txt" :content_base64 (b64 "x") :roles ["nope"]} true))))))
        (testing "上传 → 解析 → 片段 → 索引"
          (let [doc (kb/upload! d lisi {:file_name "口径手册.md" :title "kbt-口径手册" :content_base64 (b64 "# 回款率")} true)]
            (is (= {:status "indexed" :chunk_count 2 :page_count 3 :warnings ["测试警告"] :roles [] :file_name "口径手册.md"}
                   (select-keys doc [:status :chunk_count :page_count :warnings :roles :file_name])))
            (is (= [[:parse "口径手册.md"] [:index {:document_ids [(:id doc)]}]] @calls))
            (is (= [1 2] (map :ordinal (kb/chunks d (:id doc) nil nil))))
            (is (= "三、回款类指标 > 3.1 回款率" (get-in (first (kb/chunks d (:id doc) nil nil)) [:metadata :location])))
            (is (= [2] (map :ordinal (kb/chunks d (:id doc) "营业收入" nil))) "片段内搜索")
            (testing "同一文件不能重复上传"
              (is (= {:code "kb.duplicate" :document_id (:id doc)}
                     (select-keys (thrown #(kb/upload! d lisi {:file_name "另一个名字.md" :content_base64 (b64 "# 回款率")} true))
                                  [:code :document_id]))))
            (testing "重新解析: 片段整体替换 (同一事务)"
              (reset! calls [])
              (kb/reprocess! (assoc-in d [:ai :opts :chunks] [(first chunks-fixture)]) lisi (:id doc) true)
              (is (= 1 (:chunk_count (kb/get-doc d (:id doc)))))
              (is (= [1] (map :ordinal (kb/chunks d (:id doc) nil nil)))))
            (testing "可见范围: 限定建模师后, 业务分析师检索不到"
              (is (some #{(:id doc)} (kb/visible-ids query-fn zhangwei)))
              (kb/update! d lisi (:id doc) {:roles ["modeler"]})
              (is (not-any? #{(:id doc)} (kb/visible-ids query-fn zhangwei)))
              (is (some #{(:id doc)} (kb/visible-ids query-fn lisi))))
            (testing "解析失败 → failed 并记录原因"
              (let [bad (kb/upload! d lisi {:file_name "坏文件.pdf" :title "kbt-坏文件" :content_base64 (b64 "%PDF")} true)]
                (is (= "failed" (:status bad)))
                (is (str/includes? (:error bad) "无法读取 PDF"))
                (is (not-any? #{(:id bad)} (kb/visible-ids query-fn lisi)) "失败的文档不参与检索")))
            (testing "删除: 通知 AI Plane 移除, 记审计"
              (reset! calls [])
              (kb/delete! d lisi (:id doc))
              (is (= [[:index {:document_ids [(:id doc)] :remove true}]] @calls))
              (is (= "kb.not_found" (:code (thrown #(kb/get-doc d (:id doc))))))
              (is (= ["kb.delete" "kb.update" "kb.reprocess" "kb.upload"]
                     (map :action (q "SELECT action FROM askdata.audit_log WHERE object_type = 'kb_document' AND object_id = ? ORDER BY id DESC"
                                     (str (:id doc)))))))))
        (finally (cleanup!))))))

;; ---------------------------------------------------------------- 路由 (纯函数)
(def hit {:relevant true :strong true :title "口径手册" :location "3.1 回款率" :content "回款率 = …" :document_id 7 :chunk_id 70})
(def weak (assoc hit :relevant false :strong false :chunk_id 71))

(deftest route-decisions
  (testing "知识类问法 + 相关片段 → 按资料回答, 片段编号从 1 开始"
    (let [r (kb/route {:intent "metric_query"} {:kind "knowledge" :hits [hit weak]} [])]
      (is (= :answer (:mode r)))
      (is (= [[1 "document" 70]] (map (juxt :n :kind :chunk_id) (:sources r))))))
  (testing "知识类问法, 没有相关片段但计划里的指标有口径说明 → 用口径说明回答"
    (let [r (kb/route {:intent "metric_query"} {:kind "knowledge" :hits [weak]}
                      [{:ref "metric.sales_revenue" :label "销售收入" :text "已完成订单的不含税金额"}])]
      (is (= [{:n 1 :kind "semantic" :ref "metric.sales_revenue" :title "指标口径 · 销售收入" :location "语义模型"
               :content "销售收入：已完成订单的不含税金额" :strong true}]
             (:sources r)))))
  (testing "规划拒答 (未定义指标) + 问法可能是知识类 → 按资料回答"
    (is (= :answer (:mode (kb/route {:intent "reject" :reject {:reason "undefined_metric"}} {:kind "maybe" :hits [hit]} [])))))
  (testing "澄清 (找不到指标) + 知识类 → 按资料回答; 澄清 (歧义词) → 照常"
    (is (= :answer (:mode (kb/route {:intent "clarify" :clarify {:reason "missing_metric"}} {:kind "maybe" :hits [hit]} []))))
    (is (nil? (kb/route {:intent "clarify" :clarify {:reason "ambiguous_term"}} {:kind "maybe" :hits [hit]} []))))
  (testing "明显的数据问题被拒答 (没有这个指标) → 拒答并附相关资料"
    (is (= :related (:mode (kb/route {:intent "reject" :reject {:reason "undefined_metric"}} {:kind "data" :hits [hit]} [])))))
  (testing "数据问题照常; 越权拒答不附资料; 没有相关片段照常"
    (is (nil? (kb/route {:intent "metric_query"} {:kind "data" :hits [hit]} [])))
    (is (nil? (kb/route {:intent "metric_query"} {:kind "maybe" :hits [hit]} [])))
    (is (nil? (kb/route {:intent "reject" :reject {:reason "policy_denied"}} {:kind "maybe" :hits [hit]} [])))
    (is (nil? (kb/route {:intent "reject" :reject {:reason "undefined_metric"}} {:kind "knowledge" :hits [weak]} [])))))

;; ---------------------------------------------------------------- 问数集成
(def plans
  {"回款率怎么算?" {:version "1.0" :intent "reject" :question "回款率怎么算?"
                   :reject {:reason "undefined_metric" :message "没有回款率这个指标" :suggestions []}}
   "今年的回款率是多少" {:version "1.0" :intent "reject" :question "今年的回款率是多少"
                          :reject {:reason "undefined_metric" :message "没有回款率这个指标" :suggestions []}}
   "上个月销售收入" (get (into {} (map (fn [[_ p]] [(:question p) p])) (fx/acceptance-plans)) "上个月销售收入是多少?")})

(defn- ask-case [d username question]
  (let [{:keys [query-fn]} d
        events (atom [])
        run-id (ask/ask! d (user query-fn username) {:question question} (fn [e data] (swap! events conj [e data])))]
    {:events @events :run (query-fn :get-run {:id run-id :tenant_id 1})
     :audit (map :action (query-fn :audit-actions-for {:tenant_id 1 :object_id run-id}))}))

(deftest ask-routes-through-the-knowledge-base
  (if-not (test-db?)
    (println "跳过 kb-test: 当前不是 askdata_test 库")
    (let [search (fn [{:keys [query doc_ids]}]
                   {:kind ({"回款率怎么算?" "knowledge" "今年的回款率是多少" "data"} query "data")
                    :hits (if (seq doc_ids) [hit] []) :mode "hybrid"})
          found {:found true :text "回款率 = 实际回款 ÷ 应收账款 [1]。" :cited [1] :mode "llm" :llm_calls [{:node "kb_answer"}]}
          {:keys [query-fn calls] :as d} (deps {:plans plans :search search :answer (constantly found)})
          lisi (user query-fn "lisi")]
      (cleanup!)
      (try
        (let [doc (kb/upload! d lisi {:file_name "kbt.md" :title "kbt-资料" :content_base64 (b64 "# kbt ask")} true)
              d (assoc-in d [:ai :opts :search]
                          (fn [req] (update (search req) :hits (fn [hs] (mapv #(assoc % :document_id (:id doc)) hs)))))]
          (testing "知识类问题 → 按资料回答: 不执行 SQL, 记 kb.answer, 存 doc_answer"
            (reset! calls [])
            (let [{:keys [events run audit]} (ask-case d "zhangwei" "回款率怎么算?")
                  answer (some #(when (= :answer (first %)) (second %)) events)]
              (is (= [:run :stage :stage :answer :done] (map first events)))
              (is (= "reading" (:stage (second (nth events 2)))))
              (is (= "回款率 = 实际回款 ÷ 应收账款 [1]。" (:text answer)))
              (is (= [{:n 1 :cited true :title "口径手册" :document_id (:id doc)}]
                     (map #(select-keys % [:n :cited :title :document_id]) (get-in answer [:doc :sources]))))
              (is (= ["succeeded" "doc_answer"] [(:status run) (:intent run)]))
              (is (= "llm" (:mode (ws/->data (:doc_answer run)))))
              (is (= ["ask" "kb.answer"] audit))
              (is (some #(= :search (first %)) @calls))
              (is (not-any? #(= :execute (first %)) @calls))
              (testing "可见文档 id 由 Core 决定并传给 AI Plane"
                (is (some #{(:id doc)} (:doc_ids (second (some #(when (= :search (first %)) %) @calls))))))))
          (testing "数据问题被拒答 → 拒答卡片附相关资料 (不调用回答)"
            (reset! calls [])
            (let [{:keys [events run]} (ask-case d "zhangwei" "今年的回款率是多少")
                  answer (some #(when (= :answer (first %)) (second %)) events)]
              (is (= "undefined_metric" (get-in answer [:reject :reason])))
              (is (= ["口径手册"] (map :title (:related answer))))
              (is (not-any? #(= :answer (first %)) @calls))
              (is (= "rejected" (:status run)))
              (is (= "related" (:mode (ws/->data (:doc_answer run)))))))
          (testing "资料回答不了 (found=false) → 照常拒答并附相关资料"
            (let [d (assoc-in d [:ai :opts :answer] (constantly {:found false :text "" :cited [] :mode "llm" :llm_calls []}))
                  {:keys [events run]} (ask-case d "zhangwei" "回款率怎么算?")
                  answer (some #(when (= :answer (first %)) (second %)) events)]
              (is (= "undefined_metric" (get-in answer [:reject :reason])))
              (is (= 1 (count (:related answer))))
              (is (= "rejected" (:status run)))))
          (testing "数据问题照常查数"
            (reset! calls [])
            (let [{:keys [run]} (ask-case d "admin" "上个月销售收入")]
              (is (= "succeeded" (:status run)))
              (is (not= "doc_answer" (:intent run)))
              (is (some #(= :execute (first %)) @calls))))
          (testing "检索失败不影响问数"
            (let [d (assoc-in d [:ai :opts :search] (fn [_] (throw (ex-info "AI Plane 不可达" {}))))
                  {:keys [run]} (ask-case d "zhangwei" "回款率怎么算?")]
              (is (= "rejected" (:status run))))))
        (finally (cleanup!))))))

;; ---------------------------------------------------------------- 口径建议
(deftest suggestions-validate-and-apply
  (if-not (test-db?)
    (println "跳过 kb-test: 当前不是 askdata_test 库")
    (let [extract (fn [{:keys [chunks objects]}]
                    (is (= "kbt-口径手册" (:title (first chunks))))
                    (is (some #(= "metric.sales_revenue" (:ref %)) (:metrics objects)))
                    (is (some #{"营收"} (:synonyms (some #(when (= "metric.sales_revenue" (:ref %)) %) (:metrics objects)))))
                    {:synonyms [{:text "营业收入" :target "metric.sales_revenue" :n 2 :quote "也常说“营业收入”"}
                                {:text "营收" :target "metric.sales_revenue" :n 2}            ; 已有 → 不再建议
                                {:text "销售收入" :target "metric.sales_revenue" :n 2}        ; 就是名称 → 不建议
                                {:text "区域" :target "metric.sales_revenue" :n 2}            ; 已是大区的同义词 → 冲突
                                {:text "开票收入" :target "metric.nope" :n 2}]                ; 对象不存在 → 丢弃
                     :definitions [{:ref "metric.sales_revenue" :text "已完成订单的不含税销售金额, 不扣减退货。" :n 2}
                                   {:ref "metric.order_count" :text "已完成订单数量 (去重)。" :n 2}]    ; 与现在一样 → 丢弃
                     :new_metrics [{:label "回款率" :definition "实际回款 ÷ 应收账款" :synonyms ["回款比例" "营收"] :n 1}
                                   {:label "销售收入" :definition "x" :n 2}]                 ; 已有 → 丢弃
                     :model "stub" :batches 1 :failed_batches 0})
          {:keys [query-fn] :as d} (deps {:extract extract})
          lisi (user query-fn "lisi")
          original (query-fn :get-object {:tenant_id 1 :ref "metric.sales_revenue"})]
      (cleanup!)
      (try
        (let [doc (kb/upload! d lisi {:file_name "kbt2.md" :title "kbt-口径手册" :content_base64 (b64 "# kbt suggest")} true)
              {:keys [items model chunks]} (suggest/suggest! d {:document_ids [(:id doc)]})
              by (fn [t] (filter #(= t (:type %)) items))]
          (is (= "stub" model))
          (is (= 2 chunks))
          (is (= [["营业收入" "new" nil] ["区域" "conflict" "“区域”已是 大区 的同义词"]]
                 (map (juxt :text :status :message) (by "synonym"))))
          (is (= {:document_id (:id doc) :title "kbt-口径手册" :location "2.1 销售收入" :quote "也常说“营业收入”"}
                 (dissoc (:source (first (by "synonym"))) :chunk_id)))
          (is (= [["metric.sales_revenue" "已完成订单的不含税销售金额; 不扣减退货; 按下单日期统计; 大区按客户归属。"]]
                 (map (juxt :ref :current) (by "definition"))))
          (is (= [["回款率" ["回款比例"]]] (map (juxt :label :synonyms) (by "new_metric"))) "已有的说法不作为新指标的别称")
          (is (every? :id items))
          (testing "采纳: 同义词 (来源 文档) 与口径说明写入工作区; 不合法的逐条报错"
            (let [r (suggest/apply! d lisi {:items [{:type "synonym" :text "营业收入" :target "metric.sales_revenue"}
                                                    {:type "definition" :ref "metric.sales_revenue" :text "已完成订单的不含税销售金额, 不扣减退货。"}
                                                    {:type "synonym" :text "开票收入" :target "metric.nope"}]})]
              (is (= 2 (:applied r)))
              (is (= [["synonym" "开票收入"]] (map (juxt :type :text) (:failed r))))
              (is (= [{:source "document" :status "approved"}]
                     (q "SELECT source, status FROM askdata.sm_term WHERE text = '营业收入'")))
              (is (= "已完成订单的不含税销售金额, 不扣减退货。"
                     (:definition_text (ws/->data (:definition (query-fn :get-object {:tenant_id 1 :ref "metric.sales_revenue"}))))))
              (is (= {:synonyms [["营业收入" "metric.sales_revenue"]] :definitions ["metric.sales_revenue"] :failed 1}
                     (ws/->data (:detail (first (q "SELECT CAST(detail AS text) AS detail FROM askdata.audit_log WHERE action = 'kb.suggestions.apply' AND actor_id = ? ORDER BY id DESC LIMIT 1" (:id lisi))))))))))
        (finally
          (cleanup!)
          (q "DELETE FROM askdata.sm_term WHERE source = 'document'")
          (let [cur (query-fn :get-object {:tenant_id 1 :ref "metric.sales_revenue"})]
            (when (not= (:revision cur) (:revision original))
              (ws/update-object! query-fn (:id lisi) "metric" (ws/->data (:definition original)) (:revision cur) "测试还原"))))))))
