(ns hongchuang.askdata.ai.client
  "调用 AI Plane 内部 API (05 §3)。"
  (:require
   [clojure.tools.logging :as log]
   [hato.client :as hc]
   [integrant.core :as ig]
   [jsonista.core :as json]))

(defprotocol AIPlane
  (plan! [this req])
  (execute! [this signed])
  (narrate! [this req])
  (preview! [this signed] "指标试算: 签名负载中带工作区快照")
  (validate-model! [this req] "发布前校验: 每个指标可编译, 可选 EXPLAIN")
  (datasource-test! [this req] "连通 + 只读测试: {:code} 或 {:config} (保存前测试)")
  (introspect! [this req] "扫描 Schema: {:code}")
  (sample! [this req] "样例数据: {:code :schema_name :table :limit}")
  (profile! [this req] "全表统计: {:code :schema_name :table :columns} → 行数、空值、去重、范围与高频值")
  (ddl-draft! [this req] "建表草案: {:datasource :intent|:sample :table :schema_name} → {:ir :ddl :target}")
  (ddl-apply! [this req] "执行建表: {:datasource :ir :dry_run :confirm} → {:statements :executed :readback}")
  (reload-datasources! [this] "数据源增改后让 AI Plane 立即重新读取")
  (link! [this req] "链接诊断: {:question :release_id :snapshot?} → 词典命中/时间/没命中的片段与近邻/规则草稿")
  (eval-parse! [this req] "解析验收用例 YAML: {:yaml} → {:cases}")
  (eval-check! [this req] "评测逐项检查: {:expect :actual :as_of :compare :golden} → {:checks}")
  (labels! [this req] "中文名称建议: {:items [{:ref :kind :name …}]} → {:labels [{:ref :label}] :model}; 没有大模型时 409")
  (health! [this] "AI Plane 状态: {:llm :embedding :vector_store :datasources}")
  (kb-parse! [this req] "解析资料: {:file_name :content_base64} → {:chunks [{:ordinal :content :metadata}] :chars :pages? …}")
  (kb-index! [this req] "(重新) 加载文档片段并建索引: {:document_ids [..] :remove?}")
  (kb-search! [this req] "检索: {:query :doc_ids :k} → {:hits [...] :kind (knowledge|maybe|data) :mode}")
  (kb-answer! [this req] "按资料回答: {:question :sources [{:n :title :location :content :strong}]} → {:found :text :cited :mode}")
  (kb-extract! [this req] "口径建议: {:chunks [{:n :title :location :content}] :objects {...}} → {:synonyms :definitions :new_metrics}")
  (parse-detect! [this req] "格式识别 + 内置解析: {:text} 或 {:file_name :content_base64} → {:detect :parse :requires_llm}")
  (parse-codegen! [this req] "LLM 生成并试跑解析代码 → {:code :preview :attempts :fixed :logs}")
  (parse-run! [this req] "沙箱运行解析代码: {:code :text} → {:columns :rows :logs}")
  (parse-export! [this req] "基于原始输入全量重跑解析器并导出 CSV/JSON")
  (parse-load! [this req] "解析结果落库: {:datasource :table :columns :rows :create} → {:total_rows}")
  (federation-validate! [this req] "联邦视图 SQL 校验: {:sql :sources} → {:sql :params :sources [{:code :type :label :tables}]}")
  (federation-query! [this req] "跨源联邦查询: {:sql :sources :params :limit :timeout_ms} → {:columns :rows :row_count :truncated :sources :warnings}")
  (graph-overview! [this req] "图概览: {:datasource} → {:nodes :relationships :labels :relationship_types}")
  (graph-search! [this req] "实体检索: {:datasource :label :keyword :limit} → {:items [node]}")
  (graph-neighbors! [this req] "邻居展开: {:datasource :node_id :depth :limit} → {:root :nodes :edges}")
  (graph-path! [this req] "最短路径: {:datasource :from_id :to_id :max_depth} → {:found :nodes :edges :length}")
  (graph-all-paths! [this req] "全部简单路径: {:datasource :from_id :to_id :max_depth :max_paths} → {:found :paths [{:nodes :names :length}] :path_count :truncated :hop_spread :graph_nodes :reachable_nodes}")
  (graph-patterns! [this req] "关系模式发现: {:datasource :limit} → {:patterns [{:from_label :rel_type :to_label :count :sample}] :pattern_count :graph_nodes :graph_relationships}")  (graph-communities! [this req] "社区发现: {:datasource :label :limit :min_size} → {:algorithm :modularity :communities :assignment :nodes :edges}")
  (graph-cypher! [this req] "只读 Cypher: {:datasource :cypher :params :limit} → {:columns :rows :row_count :truncated}"))

(defn- decode [s] (json/read-value s json/keyword-keys-object-mapper))

(defn- call [{:keys [base-url token timeout-ms http]} path body trace-id]
  (let [resp (try
               (hc/post (str base-url path)
                        {:http-client http
                         :timeout (or timeout-ms 90000)
                         :throw-exceptions? false
                         :headers {"content-type" "application/json"
                                   "authorization" (str "Bearer " token)
                                   "x-trace-id" (or trace-id "")}
                         :body (json/write-value-as-string body)})
               (catch Exception e
                 (log/warn e "AI Plane 不可达" path)
                 (throw (ex-info "AI Plane 不可达" {:code "ai.unavailable" :status 502} e))))
        data (try (decode (:body resp)) (catch Exception _ {:raw (:body resp)}))]
    (if (<= 200 (:status resp) 299)
      data
      (throw (ex-info (or (get-in data [:error :message]) (str "AI Plane 返回 " (:status resp)))
                      {:code (or (get-in data [:error :code]) "ai.error") :status (:status resp) :body data})))))

(defrecord HttpAIPlane [opts]
  AIPlane
  (plan! [_ req] (call opts "/internal/v1/plan" req (:run_id req)))
  (execute! [_ signed] (call opts "/internal/v1/execute" signed nil))
  (narrate! [_ req] (call opts "/internal/v1/narrate" req (:run_id req)))
  (preview! [_ signed] (call opts "/internal/v1/preview" signed nil))
  (validate-model! [_ req] (call opts "/internal/v1/model/validate" req nil))
  (datasource-test! [_ req] (call opts "/internal/v1/datasource/test" req nil))
  (introspect! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/introspect" req nil))
  (sample! [_ req] (call opts "/internal/v1/sample" req nil))
  (profile! [_ req] (call (assoc opts :timeout-ms 300000) "/internal/v1/profile" req nil))
  (ddl-draft! [_ req]
    (call (assoc opts :timeout-ms (Long/getLong "askdata.ddl-draft-timeout-ms" (long 180000)))
          "/internal/v1/ddl/draft" req nil))
  (ddl-apply! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/ddl/apply" req nil))
  (reload-datasources! [_] (call opts "/internal/v1/datasources/reload" {} nil))
  (link! [_ req] (call opts "/internal/v1/link" req nil))
  (eval-parse! [_ req] (call opts "/internal/v1/eval/parse" req nil))
  (eval-check! [_ req] (call opts "/internal/v1/eval/check" req nil))
  (labels! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/labels/suggest" req nil))
  (kb-parse! [_ req] (call (assoc opts :timeout-ms 300000) "/internal/v1/kb/parse" req nil))
  (kb-index! [_ req] (call (assoc opts :timeout-ms 300000) "/internal/v1/kb/index" req nil))
  (kb-search! [_ req] (call (assoc opts :timeout-ms 30000) "/internal/v1/kb/search" req nil))
  (kb-answer! [_ req] (call opts "/internal/v1/kb/answer" req nil))
  (kb-extract! [_ req] (call (assoc opts :timeout-ms 300000) "/internal/v1/kb/extract" req nil))
  (parse-detect! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/parse/detect" req nil))
  (parse-codegen! [_ req] (call (assoc opts :timeout-ms 300000) "/internal/v1/parse/codegen" req nil))
  (parse-run! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/parse/run" req nil))
  (parse-export! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/parse/export" req nil))
  (parse-load! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/parse/load" req nil))
  (federation-validate! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/federation/validate" req nil))
  (federation-query! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/federation/query" req nil))
  (graph-overview! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/graph/overview" req nil))
  (graph-search! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/graph/search" req nil))
  (graph-neighbors! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/graph/neighbors" req nil))
  (graph-path! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/graph/shortest-path" req nil))
  (graph-all-paths! [_ req] (call (assoc opts :timeout-ms 120000) "/internal/v1/graph/all-paths" req nil))
  (graph-patterns! [_ req] (call (assoc opts :timeout-ms 120000) "/internal/v1/graph/patterns" req nil))
  (graph-communities! [_ req] (call (assoc opts :timeout-ms 180000) "/internal/v1/graph/communities" req nil))  (graph-cypher! [_ req] (call (assoc opts :timeout-ms 60000) "/internal/v1/graph/cypher" req nil))
  (health! [_]
    (let [{:keys [base-url http]} opts
          resp (hc/get (str base-url "/internal/v1/health") {:http-client http :timeout 5000 :throw-exceptions? false})]
      (when (= 200 (:status resp)) (decode (:body resp))))))

(defmethod ig/init-key :askdata/ai-plane [_ opts]
  (->HttpAIPlane opts))
