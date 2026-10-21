(ns hongchuang.askdata.kb
  "知识库 (01 §7, 05 §2.10, ADR-019): 上传资料 → 后台解析 (AI Plane) → 写入片段 → 建索引 → 可检索。

  - 可见范围按角色: 文档的 roles 为空时所有能问数的用户可见, 否则只对这些角色可见; 检索只在可见文档里进行 (Core 决定, AI Plane 执行)。
  - 问数时 (ask/ask!) 与规划并行检索, 规划结果出来后由 route 决定: 按资料回答 / 拒答时附上相关资料 / 照常。
  - 管理 (上传、修改可见范围、重新解析、删除、看片段、检索测试) 需要 kb.manage。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.ai.client :as ai]
   [jsonista.core :as json]
   [next.jdbc :as jdbc])
  (:import
   (java.security MessageDigest)
   (java.util Base64)))

(def tenant-id 1)
(def max-bytes (* 20 1024 1024))
(def extensions #{"pdf" "docx" "xlsx" "csv" "pptx" "txt" "md"})
(def legacy {"doc" "docx" "xls" "xlsx" "ppt" "pptx"})
(def mime-types
  {"pdf" "application/pdf"
   "docx" "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
   "xlsx" "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
   "pptx" "application/vnd.openxmlformats-officedocument.presentationml.presentation"
   "csv" "text/csv" "txt" "text/plain" "md" "text/markdown"})

(defn- fail [status code message & [extra]] (throw (ex-info message (merge {:status status :code code} extra))))
(defn- ->json [x] (when (some? x) (json/write-value-as-string x)))
(defn- ->data [x]
  (cond (nil? x) nil
        (string? x) (when-not (str/blank? x) (json/read-value x json/keyword-keys-object-mapper))
        (instance? org.postgresql.util.PGobject x) (->data (.getValue ^org.postgresql.util.PGobject x))
        :else x))
(defn- pg-array [xs] (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))
(defn- split-csv [s] (vec (remove str/blank? (str/split (or s "") #","))))

(defn- audit! [query-fn user action id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "kb_document"
                     :object_id (some-> id str) :detail (->json detail) :trace_id nil}))

(defn ext-of [file-name]
  (let [n (str/lower-case (str file-name)) i (str/last-index-of n ".")]
    (when (and i (< (inc i) (count n))) (subs n (inc i)))))

(defn- sha256 [^bytes bs]
  (apply str (map #(format "%02x" (bit-and % 0xff)) (.digest (MessageDigest/getInstance "SHA-256") bs))))

;; ---------------------------------------------------------------- 查看
(defn- doc-view [row]
  (some-> row (dissoc :content :checksum) (update :roles split-csv) (update :tags split-csv) (update :warnings ->data)))

(defn list-docs [{:keys [query-fn]}]
  (mapv doc-view (query-fn :list-kb-documents {:tenant_id tenant-id})))

(defn get-doc [{:keys [query-fn]} id]
  (or (doc-view (query-fn :get-kb-document {:tenant_id tenant-id :id id}))
      (fail 404 "kb.not_found" "文档不存在或已删除")))

(defn chunks [{:keys [query-fn] :as deps} id q limit]
  (get-doc deps id)
  (mapv #(update % :metadata ->data)
        (query-fn :list-kb-chunks {:document_id id :q (not-empty (str/trim (str q))) :limit (min 2000 (or limit 500))})))

(defn file [{:keys [query-fn]} id]
  (or (query-fn :get-kb-content {:tenant_id tenant-id :id id}) (fail 404 "kb.not_found" "文档不存在或已删除")))

;; ---------------------------------------------------------------- 处理 (解析 → 片段 → 索引)
(defn- write-chunks! [{:keys [query-fn db]} id chunks]
  (let [rows (->json (mapv #(select-keys % [:ordinal :content :metadata]) chunks))]
    (if db
      (jdbc/with-transaction [tx db]
        (query-fn tx :delete-kb-chunks! {:document_id id})
        (query-fn tx :insert-kb-chunks! {:document_id id :rows rows}))
      (do (query-fn :delete-kb-chunks! {:document_id id})
          (query-fn :insert-kb-chunks! {:document_id id :rows rows})))))

(def ^:private no-stats {:chunk_count nil :char_count nil :page_count nil :warnings nil})

(defn process!
  "解析并建索引, 失败时状态为 failed 并记录原因。同步执行 (后台调用见 start-processing!)。"
  [{:keys [query-fn ai] :as deps} id]
  (let [{:keys [file_name content]} (query-fn :get-kb-content {:tenant_id tenant-id :id id})]
    (try
      (query-fn :set-kb-status! (merge no-stats {:id id :status "pending" :error nil}))
      (let [r (ai/kb-parse! ai {:file_name file_name :content_base64 (.encodeToString (Base64/getEncoder) ^bytes content)})
            cs (:chunks r)]
        (write-chunks! deps id cs)
        (query-fn :set-kb-status! {:id id :status "parsed" :error nil :chunk_count (count cs) :char_count (:chars r)
                                   :page_count (or (:pages r) (:sheets r) (:slides r))
                                   :warnings (->json (vec (:warnings r)))})
        (ai/kb-index! ai {:document_ids [id]})
        (query-fn :set-kb-status! (merge no-stats {:id id :status "indexed" :error nil}))
        (log/info "知识库文档已就绪" id file_name (count cs) "个片段"))
      (catch Exception e
        (log/warn "知识库文档处理失败" id file_name (ex-message e))
        (query-fn :set-kb-status! (merge no-stats {:id id :status "failed" :error (or (ex-message e) (str (type e)))}))))))

(defn- start-processing! [deps id wait?]
  (if wait? (process! deps id) (future (process! deps id))))

(defn- check-roles [query-fn roles]
  (let [known (set (map :code (query-fn :list-roles {:tenant_id tenant-id})))
        roles (vec (distinct (remove str/blank? (map str/trim (map str roles)))))]
    (when-let [bad (seq (remove known roles))]
      (fail 422 "kb.roles" (str "未知角色: " (str/join "、" bad))))
    roles))

(defn- check-tags [tags]
  (let [tags (vec (distinct (remove str/blank? (map #(str/trim (str %)) tags))))]
    (when (some #(> (count %) 20) tags) (fail 422 "kb.tags" "标签不能超过 20 个字"))
    (when (> (count tags) 10) (fail 422 "kb.tags" "最多 10 个标签"))
    tags))

(defn- base-name [file-name]
  (let [n (last (str/split (str file-name) #"[/\\]"))]
    (if-let [i (str/last-index-of n ".")] (subs n 0 i) n)))

(defn upload!
  "上传: {:file_name :content_base64 :title? :roles? :tags?} → 文档 (status pending, 后台解析)。
  wait? 为真时解析完再返回 (脚本与测试用)。同一文件 (内容相同) 已上传过 → 409。"
  [{:keys [query-fn] :as deps} user {:keys [file_name content_base64 title roles tags]} wait?]
  (let [file-name (str/trim (str file_name))
        ext (ext-of file-name)]
    (when (str/blank? file-name) (fail 422 "kb.file_name" "缺少文件名"))
    (when (legacy ext) (fail 422 "kb.legacy_format" (str "暂不支持旧版 Office 格式 (." ext "), 请另存为 ." (legacy ext) " 后上传")))
    (when-not (extensions ext)
      (fail 422 "kb.unsupported" (str "不支持的文件类型: " (if ext (str "." ext) "无扩展名") " (支持 PDF、Word、Excel、PPT、TXT、Markdown、CSV)")))
    (let [^bytes bs (try (.decode (Base64/getDecoder) (str/replace (str content_base64) #"\s" ""))
                         (catch IllegalArgumentException _ (fail 422 "kb.invalid_content" "文件内容不是合法的 base64")))
          _ (when (zero? (alength bs)) (fail 422 "kb.empty" "文件是空的"))
          _ (when (> (alength bs) max-bytes) (fail 413 "kb.too_large" "文件超过 20 MB"))
          checksum (sha256 bs)
          _ (when-let [d (query-fn :find-kb-checksum {:tenant_id tenant-id :checksum checksum})]
              (fail 409 "kb.duplicate" (str "这份文件已经上传过: " (:title d)) {:document_id (:id d)}))
          roles (check-roles query-fn roles)
          tags (check-tags tags)
          title (let [t (str/trim (str title))] (if (str/blank? t) (base-name file-name) t))
          _ (when (> (count title) 100) (fail 422 "kb.title" "标题不能超过 100 个字"))
          {:keys [id]} (query-fn :insert-kb-document! {:tenant_id tenant-id :title title :file_name file-name
                                                        :mime_type (mime-types ext) :size_bytes (alength bs)
                                                        :checksum checksum :content bs :roles (pg-array roles)
                                                        :tags (pg-array tags) :uploaded_by (:id user)})]
      (audit! query-fn user "kb.upload" id {:title title :file_name file-name :size_bytes (alength bs) :roles roles})
      (start-processing! deps id wait?)
      (get-doc deps id))))

(defn update! [{:keys [query-fn] :as deps} user id {:keys [title roles tags]}]
  (let [d (get-doc deps id)
        title (let [t (str/trim (str (or title (:title d))))] (if (str/blank? t) (:title d) t))
        roles (check-roles query-fn (if (some? roles) roles (:roles d)))
        tags (check-tags (if (some? tags) tags (:tags d)))]
    (when (> (count title) 100) (fail 422 "kb.title" "标题不能超过 100 个字"))
    (query-fn :update-kb-document! {:tenant_id tenant-id :id id :title title :roles (pg-array roles) :tags (pg-array tags)})
    (audit! query-fn user "kb.update" id {:title title :roles roles :tags tags})
    (get-doc deps id)))

(defn reprocess! [{:keys [query-fn] :as deps} user id wait?]
  (get-doc deps id)
  (audit! query-fn user "kb.reprocess" id {})
  (start-processing! deps id wait?)
  (get-doc deps id))

(defn delete! [{:keys [query-fn ai] :as deps} user id]
  (let [d (get-doc deps id)]
    (query-fn :delete-kb-document! {:tenant_id tenant-id :id id})
    (try (ai/kb-index! ai {:document_ids [id] :remove true})
         (catch Exception e (log/warn "通知 AI Plane 移除文档失败 (不影响删除)" id (ex-message e))))
    (audit! query-fn user "kb.delete" id {:title (:title d) :file_name (:file_name d)})
    {:deleted id}))

;; ---------------------------------------------------------------- 检索
(defn visible-ids
  "用户可检索的文档 id: 已就绪, 且没有限定角色或与用户的角色有交集。"
  [query-fn user]
  (mapv :id (query-fn :kb-visible-ids {:tenant_id tenant-id :roles (pg-array (:roles user))})))

(defn all-ids [query-fn]
  (mapv :id (filter #(= "indexed" (:status %)) (query-fn :list-kb-documents {:tenant_id tenant-id}))))

(defn search
  "检索测试 (知识库页): 在全部已就绪的文档 (或 document_ids) 里检索。"
  [{:keys [query-fn ai]} {:keys [query document_ids k]}]
  (let [q (str/trim (str query))]
    (when (str/blank? q) (fail 422 "kb.query" "请输入问题"))
    (let [ids (if (seq document_ids) (vec (filter (set (all-ids query-fn)) document_ids)) (all-ids query-fn))
          r (ai/kb-search! ai {:query q :doc_ids ids :k (or k 8)})]
      (assoc r :documents (count ids)))))

(defn search-future
  "问数时与规划并行检索用户可见的文档 (没有可见文档时只判断问法)。出错返回 nil, 不影响问数。"
  [{:keys [query-fn ai]} user question]
  (future
    (try
      (let [t (System/nanoTime)
            ids (visible-ids query-fn user)
            r (ai/kb-search! ai {:query question :doc_ids ids :k 6})]
        (assoc r :doc_ids ids :ms (quot (- (System/nanoTime) t) 1000000)))
      (catch Throwable e                ; 包括 AI Plane 版本较旧 (没有知识库接口) 等情况
        (log/warn "知识库检索失败 (照常问数)" (or (ex-message e) (str (type e))))
        nil))))

;; ---------------------------------------------------------------- 问数路由
(def ^:private fallback-reasons
  {"reject" #{"undefined_metric" "out_of_scope"}
   "clarify" #{"missing_metric" "low_confidence"}})

(defn- doc-source [h]
  (merge (select-keys h [:title :location :content :strong :document_id :chunk_id :ordinal :score])
         {:kind "document"}))

(defn- numbered [sources] (vec (map-indexed (fn [i s] (assoc s :n (inc i))) sources)))

(defn route
  "规划结果 + 检索结果 → nil (照常) | {:mode :answer :sources} (按资料回答) | {:mode :related :sources} (拒答时附相关资料)。
  definitions: 计划里指标的口径说明 [{:ref :label :text}] (知识类问题时也作为资料)。

  - 知识类问法 (“怎么算/是什么意思/有什么规定”), 有相关片段或指标口径说明 → 按资料回答;
  - 规划拒答 (未定义指标/超出范围) 或澄清 (找不到指标/把握不大), 问法不是明显的数据问题, 有相关片段 → 按资料回答;
  - 规划拒答且有相关片段 (如 “今年的回款率是多少”: 没有这个指标, 资料里有它的定义) → 拒答并附上相关资料;
  - 其余照常 (数据问题不受资料影响)。"
  [plan {:keys [hits kind]} definitions]
  (let [relevant (filterv :relevant hits)
        intent (:intent plan)
        reason (get-in plan [(keyword intent) :reason])
        fallback? (contains? (fallback-reasons intent #{}) reason)
        defs (when (= "knowledge" kind)
               (for [{:keys [ref label text]} definitions :when (not (str/blank? text))]
                 {:kind "semantic" :ref ref :title (str "指标口径 · " label) :location "语义模型" :content (str label "：" text)
                  :strong true}))]
    (cond
      (and (= "knowledge" kind) (or (seq relevant) (seq defs)))
      {:mode :answer :sources (numbered (concat defs (map doc-source (take 5 relevant))))}

      (and fallback? (#{"knowledge" "maybe"} kind) (seq relevant))
      {:mode :answer :sources (numbered (map doc-source (take 5 relevant)))}

      (and (= "reject" intent) fallback? (seq relevant))
      {:mode :related :sources (numbered (map doc-source (take 3 relevant)))}

      :else nil)))

(defn related-of
  "按资料回答没有找到答案时, 拒答卡片上附的相关资料 (最多 3 条)。"
  [plan {:keys [sources]}]
  (when (and (= "reject" (:intent plan)) (contains? (fallback-reasons "reject") (get-in plan [:reject :reason])))
    (not-empty (numbered (take 3 (filter #(= "document" (:kind %)) sources))))))

(defn source-view
  "给前端与存档的来源: 去掉内部分数, 片段原文保留 (卡片上可展开)。"
  [s cited]
  (-> (select-keys s [:n :kind :title :location :content :document_id :chunk_id :ordinal :ref])
      (assoc :cited (contains? cited (:n s)))))

(defn answer!
  "按资料回答 → {:found :text :sources :mode :llm_calls} (sources 已标 cited)。"
  [{:keys [ai]} question {:keys [sources]}]
  (let [r (ai/kb-answer! ai {:question question
                             :sources (mapv #(select-keys % [:n :title :location :content :strong :kind]) sources)})
        cited (set (:cited r))]
    (assoc r :sources (mapv #(source-view % cited) sources))))
