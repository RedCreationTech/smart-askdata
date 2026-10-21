(ns hongchuang.askdata.eval
  "端到端评测 (05 §2.8, 06 §3.8, 07 §4): 用例 (从 acceptance.yaml 导入) → 按真实问数链路逐题运行 → 逐项检查 → 汇总。

  每个用例以 as_user 的身份、在指定 Release 与基准日上走完整链路 (规划 → 审批 → 执行 → 叙述), 与真实提问相同;
  计划/澄清/拒答/行级注入/结果与黄金 SQL 的比对由 AI Plane 完成 (它能连业务库), 是否执行了 SQL 与追溯是否完整由
  Core 检查 (审计日志与 query_run)。评测在后台线程运行, 页面轮询进度。"
  (:require
   [clojure.java.io :as io]
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)

(defn- fail [status code message] (throw (ex-info message {:status status :code code})))
(defn- ->json [x] (json/write-value-as-string x))
(defn- ->data [x] (if (and (string? x) (str/blank? x)) nil (ws/->data x)))
(defn- tags-of [s] (vec (remove str/blank? (str/split (or s "") #","))))
(defn- pg-array [xs] (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))

;; ---------------------------------------------------------------- 用例
(defn list-cases [query-fn]
  (mapv (fn [c] (-> c
                    (update :history ->data) (update :expect ->data) (update :compare ->data)
                    (update :tags tags-of) (update :as_of str)))
        (query-fn :list-eval-cases {:tenant_id tenant-id})))

(defn import-cases!
  "acceptance.yaml 格式的文本 → 按 code 新增或更新用例 (不删除文件里没有的用例)。"
  [{:keys [query-fn ai]} user yaml-text]
  (let [cases (:cases (ai/eval-parse! ai {:yaml yaml-text}))
        rows (doall (for [c cases]
                      (query-fn :upsert-eval-case!
                                {:tenant_id tenant-id :code (:code c) :title (:title c) :question (:question c)
                                 :as_user (:as_user c) :as_of (:as_of c) :history (->json (:history c))
                                 :expected_intent (get-in c [:expect :intent] "metric_query") :expect (->json (:expect c))
                                 :golden_sql (:golden_sql c) :golden_datasource (:golden_datasource c)
                                 :tolerance (double (get-in c [:compare :numeric_tolerance] 0.0001))
                                 :compare (->json (:compare c)) :tags (pg-array (:tags c))})))]
    (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action "eval.import" :object_type "eval_case"
                       :object_id nil :detail (->json {:cases (count cases)}) :trace_id nil})
    {:total (count cases) :created (count (filter :inserted rows)) :updated (count (remove :inserted rows))}))

(defn demo-cases-text
  "仓库里的 Demo 验收集 (demo/acceptance.yaml), 按常见的启动目录查找。"
  []
  (or (some #(let [f (io/file %)] (when (.exists f) (slurp f)))
            ["../../demo/acceptance.yaml" "demo/acceptance.yaml" "../demo/acceptance.yaml"])
      (fail 404 "eval.demo_missing" "找不到 demo/acceptance.yaml")))

;; ---------------------------------------------------------------- 单个用例
(defn- actual-of
  "从 query_run 与流式事件还原实际输出 (与用户在界面上看到的一致)。"
  [query-fn run-id events]
  (let [row (query-fn :get-run {:id run-id :tenant_id tenant-id})
        raw (->data (:plan_raw row))
        approved (->data (:plan_approved row))
        status (:status row)]
    {:status status
     :intent (case status "clarified" "clarify" "rejected" "reject" "failed" "error" (or (:intent row) (:intent raw)))
     :plan (or (:plan approved) raw)
     :approved (:approved approved)
     :clarify (:clarify raw)
     :reject (or (get-in events [:answer :reject]) (:reject raw))
     :result (-> (:result events) (select-keys [:columns :rows]) (update :rows #(vec (take 5000 %))))
     :chart (get-in events [:chart :chart_type])
     :sql (:sql_text row)
     :answer (or (get-in events [:answer :text]) (:answer_text row))
     :error (:error events)
     :trace {:release_id (:release_id row) :plan_approved (some? approved) :sql (some? (:sql_text row))
             :evidence (some? (:evidence row))}}))

(defn- core-checks
  "Core 自己能判断的: 链路没有出错、不该执行的没执行 SQL、成功的问答追溯完整。"
  [query-fn expect run-id actual]
  (let [executed? (some #{"sql.execute"} (map :action (query-fn :audit-actions-for {:tenant_id tenant-id :object_id run-id})))]
    (cond-> []
      (= "failed" (:status actual))
      (conj {:name "pipeline" :ok false :message (str "问数链路出错: " (get-in actual [:error :message]))})
      (false? (:sql_executed expect))
      (conj {:name "sql_executed" :ok (not executed?) :message (if executed? "不应执行 SQL, 但审计日志里有 sql.execute" "")})
      (= "succeeded" (:status actual))
      (conj (let [missing (for [[k v] (:trace actual) :when (not v)] (name k))]
              {:name "trace" :ok (empty? missing) :message (if (seq missing) (str "追溯缺少: " (str/join ", " missing)) "")})))))

(defn run-case!
  "按用例跑一次完整问数并检查; 返回写入的结果。"
  [{:keys [query-fn ai] :as deps} eval-run-id release-id c]
  (let [t0 (System/nanoTime)
        user (some->> (query-fn :get-user-by-username {:tenant_id tenant-id :username (:as_user c)}) :id (ask/load-user query-fn))
        tag {:eval_run eval-run-id :eval_case (:code c)}
        ask-q (fn [q history events]
              (ask/ask! deps user {:question q :release-id release-id :as-of (:as_of c) :history history :audit-tag tag}
                        (fn [ev data] (when events (swap! events assoc ev data)))))
        result
        (if-not user
          {:run-id nil :checks [{:name "pipeline" :ok false :message (str "用户不存在: " (:as_user c))}] :actual nil}
          (let [;; 多轮: 前序问题依次提问, 审批后的计划作为后续的对话历史
                history (reduce (fn [acc q]
                                  (let [rid (ask-q q acc nil)
                                        p (:plan (->data (:plan_approved (query-fn :get-run {:id rid :tenant_id tenant-id}))))]
                                    (cond-> acc p (conj {:question q :plan p}))))
                                [] (:history c))
                events (atom {})
                run-id (ask-q (:question c) history events)
                actual (actual-of query-fn run-id @events)
                expect (:expect c)
                ai-checks (try (:checks (ai/eval-check! ai {:expect expect :as_of (:as_of c) :compare (or (:compare c) {})
                                                           :actual (dissoc actual :trace :sql :answer :error :status)
                                                           :golden (when (:golden_sql c) {:datasource (:golden_datasource c)
                                                                                          :sql (:golden_sql c)})}))
                               (catch Exception e [{:name "check" :ok false :message (str "检查失败: " (ex-message e))}]))]
            {:run-id run-id :actual actual :checks (vec (concat ai-checks (core-checks query-fn expect run-id actual)))}))
        passed (and (seq (:checks result)) (every? :ok (:checks result)))
        duration (quot (- (System/nanoTime) t0) 1000000)
        actual (:actual result)]
    (query-fn :insert-eval-result! {:eval_run_id eval-run-id :case_id (:id c) :run_id (:run-id result) :passed (boolean passed)
                                    :checks (->json (:checks result)) :duration_ms duration
                                    :actual (->json (when actual
                                                      (-> actual
                                                          (select-keys [:status :intent :plan :approved :clarify :reject :chart :sql :answer :error])
                                                          (assoc :rows (count (get-in actual [:result :rows]))
                                                                 :head (vec (take 5 (get-in actual [:result :rows])))
                                                                 :columns (mapv #(if (map? %) (:name %) %) (get-in actual [:result :columns]))))))})
    {:code (:code c) :tags (:tags c) :passed (boolean passed) :checks (:checks result) :duration_ms duration}))

;; ---------------------------------------------------------------- 评测运行
(defn summarize [results base]
  (let [by-tag (reduce (fn [m {:keys [tags passed]}]
                         (reduce #(-> %1 (update-in [%2 :total] (fnil inc 0)) (update-in [%2 :passed] (fnil + 0) (if passed 1 0)))
                                 m tags))
                       {} results)
        by-check (frequencies (for [r results c (:checks r) :when (not (:ok c))] (:name c)))
        passed (count (filter :passed results))]
    (merge base {:done (count results) :passed passed :failed (- (count results) passed)
                 :by_tag by-tag :by_check by-check :duration_ms (reduce + (map :duration_ms results))})))

(defn start!
  "新建评测运行并在后台逐题执行。opts: {:release_id? :case_codes? :tags? :notes?}; 默认生效版本、全部启用的用例。"
  [{:keys [query-fn ai releases] :as deps} user {:keys [release_id case_codes tags notes]}]
  (when (query-fn :running-eval-run {:tenant_id tenant-id})
    (fail 409 "eval.running" "已有评测正在运行, 请等它结束"))
  (let [release-id (or release_id (rel/active-id releases tenant-id) (fail 409 "release.none" "还没有生效的语义模型版本"))
        _ (or (rel/model-of releases release-id) (fail 404 "release.not_found" "版本不存在"))
        cases (cond->> (filter :enabled (list-cases query-fn))
                (seq case_codes) (filter #(some #{(:code %)} case_codes))
                (seq tags) (filter #(some (set tags) (:tags %))))
        _ (when (empty? cases) (fail 422 "eval.no_cases" "没有可运行的用例 (先导入用例, 或检查筛选条件)"))
        health (try (ai/health! ai) (catch Exception _ nil))
        base {:total (count cases) :llm (:llm health) :vectors (some? (:embedding health))}
        {:keys [id]} (query-fn :insert-eval-run! {:tenant_id tenant-id :release_id release-id :started_by (:id user)
                                                 :notes notes :summary (->json (summarize [] base))})]
    (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action "eval.run" :object_type "eval_run"
                       :object_id (str id) :detail (->json {:cases (count cases) :release_id release-id}) :trace_id nil})
    (future
      (try
        (let [results (reduce (fn [acc c]
                                (let [r (try (run-case! deps id release-id c)
                                             (catch Exception e
                                               (log/warn e "评测用例出错" (:code c))
                                               {:code (:code c) :tags (:tags c) :passed false :duration_ms 0
                                                :checks [{:name "pipeline" :ok false :message (ex-message e)}]}))
                                      acc (conj acc r)]
                                  (query-fn :update-eval-run! {:tenant_id tenant-id :id id :status "running"
                                                               :summary (->json (summarize acc base))})
                                  acc))
                              [] cases)]
          (query-fn :update-eval-run! {:tenant_id tenant-id :id id :status (if (every? :passed results) "passed" "failed")
                                       :summary (->json (summarize results base))}))
        (catch Throwable e
          (log/error e "评测运行失败" id)
          (query-fn :update-eval-run! {:tenant_id tenant-id :id id :status "error"
                                       :summary (->json (assoc base :error (ex-message e)))}))))
    {:id id :total (count cases)}))

(defn- run-view [r] (-> r (update :summary ->data)))

(defn list-runs [query-fn] (mapv run-view (query-fn :list-eval-runs {:tenant_id tenant-id})))

(defn get-run [query-fn id]
  (let [r (or (query-fn :get-eval-run {:tenant_id tenant-id :id id}) (fail 404 "eval.not_found" "评测运行不存在"))]
    (assoc (run-view r)
           :results (mapv #(-> % (update :checks ->data) (update :actual ->data) (update :tags tags-of))
                          (query-fn :list-eval-results {:eval_run_id id})))))
