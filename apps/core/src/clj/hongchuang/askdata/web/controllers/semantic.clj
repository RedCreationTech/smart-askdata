(ns hongchuang.askdata.web.controllers.semantic
  "语义模型管理 API (05 §2.5 §2.6)。编辑需要 model.edit, 发布/回滚需要 model.publish。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.pipeline :as pipeline]
   [hongchuang.askdata.semantic.bootstrap :as bootstrap]
   [hongchuang.askdata.semantic.labels :as labels]
   [hongchuang.askdata.semantic.graph :as graph]
   [hongchuang.askdata.semantic.ontology :as ontology]
   [hongchuang.askdata.semantic.service :as svc]
   [hongchuang.askdata.semantic.release :as release]
   [hongchuang.askdata.semantic.terms :as terms]
   [hongchuang.askdata.semantic.workspace :as ws]
   [ring.util.http-response :as http]))

(def tenant-id ws/tenant-id)

(defn- err [status code message & [extra]]
  {:status status :body {:error (merge {:code code :message message} extra)}})

(defn guarded
  "登录 + 权限检查 (perm 为字符串, 或权限集合表示有其一即可), 并把 ex-info {:status :code} 转为错误响应。"
  [{:keys [query-fn]} req perm f]
  (if-let [id (get-in req [:session :identity :id])]
    (let [u (ask/load-user query-fn id)]
      (if (if (set? perm) (some (:permissions u) perm) (contains? (:permissions u) perm))
        (try (f u)
             (catch clojure.lang.ExceptionInfo e
               (let [{:keys [status code errors]} (ex-data e)]
                 (if status
                   (err status code (ex-message e) (when errors {:errors errors}))
                   (throw e)))))
        (err 403 "auth.forbidden" "没有该操作的权限")))
    (err 401 "auth.required" "请先登录")))

(defn- object-view [row]
  (let [d (ws/->data (:definition row))]
    {:kind (:kind row) :ref (:ref row) :label (:label row) :owner (:owner row)
     :tags (remove str/blank? (str/split (or (:tags row) "") #","))
     :status (:status row) :revision (:revision row) :updated_at (:updated_at row)
     :type (:type d)}))

;; ---------------------------------------------------------------- 对象
(defn list-objects [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [{:strs [kind q]} (:query-params req)
            pending (set (map :ref (let [c (svc/changes deps)] (concat (:added c) (:changed c) (:removed c)))))]
        (http/ok {:items (mapv #(assoc (object-view %) :pending (contains? pending (:ref %)))
                               (query-fn :list-objects {:tenant_id tenant-id :kind (not-empty kind) :q (not-empty q)}))})))))

(defn get-object [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [ref (get-in req [:path-params :ref])]
        (if-let [row (query-fn :get-object {:tenant_id tenant-id :ref ref})]
          (let [snap (ws/snapshot query-fn)]
            (http/ok {:object (object-view row)
                      :definition (ws/->data (:definition row))
                      :used_by (ws/used-by snap ref)
                      :terms (filter #(= (:target %) ref) (ws/load-terms query-fn))
                      :history (mapv #(dissoc % :definition) (query-fn :object-history {:tenant_id tenant-id :ref ref}))}))
          (err 404 "not_found" "对象不存在"))))))

(defn create-object [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u]
      (let [{:keys [kind definition]} (get-in req [:parameters :body])
            errs (ws/shape-errors kind definition)]
        (if (seq errs)
          (err 422 (:code (first errs)) (:message (first errs)))
          (http/created (str "/api/v1/semantic/objects/" (:ref definition))
                        (ws/create-object! query-fn (:id u) kind definition)))))))

(defn update-object [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u]
      (let [ref (get-in req [:path-params :ref])
            {:keys [definition revision note]} (get-in req [:parameters :body])
            row (query-fn :get-object {:tenant_id tenant-id :ref ref})]
        (cond
          (nil? row) (err 404 "not_found" "对象不存在")
          (not= ref (:ref definition)) (err 422 "object.ref" "不允许修改 ref (改名请新建对象并废弃旧对象)")
          :else (let [errs (ws/shape-errors (:kind row) definition)]
                  (if (seq errs)
                    (err 422 (:code (first errs)) (:message (first errs)))
                    (http/ok (ws/update-object! query-fn (:id u) (:kind row) definition revision (or note "修改"))))))))))

(defn deprecate-object [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ws/deprecate! query-fn (:id u) (get-in req [:path-params :ref])
                                    (get-in req [:parameters :body :revision]))))))

(defn meta-info
  "编辑器下拉数据: 数据集、维度 (含可达关系)、指标。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [snap (ws/snapshot query-fn)
            model (hongchuang.askdata.semantic.release/index-model 0 snap)]
        (http/ok {:datasets (mapv #(select-keys % [:ref :label :datasource]) (:datasets snap))
                  :dimensions (mapv #(select-keys % [:ref :label :dataset :type :value_labels]) (:dimensions snap))
                  :metrics (mapv #(select-keys % [:ref :label :type]) (:metrics snap))
                  :reachable (into {} (for [d (:datasets snap)]
                                        [(:ref d) (vec (for [x (:datasets snap)
                                                             :when (hongchuang.askdata.semantic.release/reachable? model (:ref d) (:ref x))]
                                                         (:ref x)))]))})))))

;; ---------------------------------------------------------------- 数据集与关系页
(defn structure
  "数据集、维度、关系的完整定义与状态 (06 §3.3)。数据集附带扫描结果中的表 id 与引用它的指标数。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [rows (query-fn :list-objects {:tenant_id tenant-id :kind nil :q nil})
            c (svc/changes deps)
            pending (set (map :ref (concat (:added c) (:changed c) (:removed c))))
            tables (into {} (map (juxt (juxt :datasource :schema_name :table_name) identity))
                         (query-fn :list-schema-table-index {:tenant_id tenant-id}))
            metric-use (frequencies (for [r rows :when (and (= "metric" (:kind r)) (not= "deprecated" (:status r)))
                                          :let [ds (get-in (ws/->data (:definition r)) [:measure :dataset])] :when ds]
                                      ds))
            view (fn [r] (let [d (ws/->data (:definition r))]
                           (cond-> {:ref (:ref r) :label (:label r) :status (:status r) :revision (:revision r)
                                    :pending (contains? pending (:ref r)) :updated_at (:updated_at r) :definition d}
                             (= "dataset" (:kind r))
                             (assoc :metric_count (metric-use (:ref r) 0)
                                    :schema_table (select-keys (tables [(:datasource d) (get-in d [:source :schema]) (get-in d [:source :table])])
                                                               [:id :datasource_id])))))
            of (fn [k] (mapv view (filter #(= k (:kind %)) rows)))]
        (http/ok {:datasets (of "dataset") :dimensions (of "dimension") :relationships (of "relationship")})))))

;; ---------------------------------------------------------------- 从 Schema 生成草稿
(defn bootstrap-drafts [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (bootstrap/bootstrap! deps u (get-in req [:parameters :body]))))))

(defn labels-suggest
  "名称不含汉字的数据集/维度 → 大模型给出的中文名称建议 (不写入, 由界面确认后调用 labels-apply)。"
  [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok (labels/suggest! deps (get-in req [:parameters :body]))))))

(defn labels-apply [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (labels/apply! deps u (get-in req [:parameters :body]))))))

;; ---------------------------------------------------------------- 同义词 (06 §3.4)
(defn list-terms
  "默认只返回已生效的 (编辑器用); ?status=all 返回全部状态与目标的可读文字 (同义词管理页用)。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (http/ok {:items (if (= "all" (get-in req [:query-params "status"]))
                         (terms/list-all query-fn)
                         (ws/load-terms query-fn))}))))

(defn create-term [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u] (http/created "/api/v1/semantic/terms" (terms/create! query-fn u (get-in req [:parameters :body]))))))

(defn update-term [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (terms/update! query-fn u (parse-long (get-in req [:path-params :id])) (get-in req [:parameters :body]))))))

(defn review-terms [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u] (let [{:keys [ids status]} (get-in req [:parameters :body])]
              (http/ok (terms/review! query-fn u ids status))))))

(defn import-terms [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (terms/import! query-fn u (get-in req [:parameters :body]))))))

(defn export-terms [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_] {:status 200
             :headers {"Content-Type" "text/csv; charset=utf-8"
                       "Content-Disposition" "attachment; filename=\"terms.csv\""}
             :body (terms/export-csv query-fn)})))

(defn delete-term [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (query-fn :delete-term! {:tenant_id tenant-id :id (parse-long (get-in req [:path-params :id]))})
      (http/no-content))))

(defn link-test [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok (terms/link-test deps (get-in req [:parameters :body]))))))

;; ---------------------------------------------------------------- 校验 / 试算 / 发布
(defn changes [deps req]
  (guarded deps req "model.edit" (fn [_] (http/ok (svc/changes deps)))))

(defn validate [deps req]
  (guarded deps req "model.edit" (fn [_] (http/ok (svc/validate-workspace deps {:explain true})))))

(defn preview [deps req]
  (guarded deps req "model.edit" (fn [u] (http/ok (svc/preview! deps u (get-in req [:parameters :body]))))))

(defn publish [deps req]
  (guarded deps req "model.publish" (fn [u] (http/created "/api/v1/releases" (svc/publish! deps u (get-in req [:parameters :body]))))))

(defn release-diff [deps req]
  (guarded deps req "model.edit"
    (fn [_] (http/ok (svc/release-diff deps (parse-long (get-in req [:path-params :id]))
                                       (not-empty (get-in req [:query-params "against"])))))))

(defn activate [deps req]
  (guarded deps req "model.publish"
    (fn [u] (http/ok (svc/activate! deps u (parse-long (get-in req [:path-params :id])))))))

;; ---------------------------------------------------------------- 动态业务本体
(defn ontology-view
  "当前本体、自动推导候选、覆盖率与跨源关系。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [snap (ws/snapshot query-fn)
            active-actions (into {} (map (juxt :ref :pipeline_id)) (:actions (svc/active-snapshot deps)))
            rows (query-fn :list-objects {:tenant_id tenant-id :kind nil :q nil})
            objects (vec (for [r rows :when (#{"entity" "entity_relationship" "action"} (:kind r))]
                           {:kind (:kind r) :ref (:ref r) :label (:label r) :status (:status r)
                            :revision (:revision r) :active_pipeline_id (get active-actions (:ref r))
                            :definition (ws/->data (:definition r))}))]
        (http/ok {:objects objects
                  :entities (:entities snap)
                  :entity_relationships (:entity_relationships snap)
                  :actions (:actions snap)
                  :pipelines (mapv #(select-keys % [:id :code :name :status])
                                   (query-fn :list-data-pipelines {:tenant_id tenant-id}))
                  :candidates (ontology/suggest snap)
                  :health (ontology/health snap)})))))

(defn ontology-bootstrap [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (ontology/bootstrap! deps u)))))

(defn ontology-evolution
  "结构扫描差异 → 本体演进提案；只生成建议，不绕过工作区发布审批。"
  [deps req]
  (guarded deps req #{"model.edit" "datasource.manage"}
    (fn [_]
      (let [{:keys [changes impacts]} (get-in req [:parameters :body])]
        (http/ok (ontology/evolution-plan changes impacts))))))

(defn- run-ontology-action
  "执行业务动作绑定的低代码编排。动作仍是版本化本体对象，执行沿用编排的数据源权限、策略与审计。"
  [{:keys [query-fn] :as deps} req preview?]
  (guarded deps req "ask"
    (fn [u]
      (if (and preview? (not (contains? (:permissions u) "model.edit")))
        (err 403 "permission.denied" "试跑草稿需要模型编辑权限")
        (let [ref (get-in req [:path-params :ref])
            id (when-not preview? (release/active-id (:releases deps) tenant-id))
            snapshot (when id (:snapshot (release/model-of (:releases deps) id)))
            row (when preview? (query-fn :get-object {:tenant_id tenant-id :ref ref}))
            definition (if preview?
                         (when (= "action" (:kind row)) (ws/->data (:definition row)))
                         (some #(when (= ref (:ref %)) %) (:actions snapshot)))
            pipeline-id (:pipeline_id definition)]
        (cond
          (nil? definition) (err 404 "ontology.action_not_found" (if preview? "工作区没有该业务动作" "当前生效版本没有该业务动作"))
          (nil? pipeline-id) (err 422 "ontology.action_unbound" "业务动作尚未绑定低代码编排")
          :else
          (http/ok {:action ref :source (if preview? "workspace" "release") :release_id id :version_label (get-in snapshot [:release :version_label]) :kind (:kind definition) :entity (:entity definition)
                    :result (pipeline/run-saved deps u pipeline-id
                                                {:params (merge (:params definition)
                                                                (get-in req [:parameters :body :params]))
                                                 :limit (get-in req [:parameters :body :limit])})})))))))

(defn execute-ontology-action [deps req] (run-ontology-action deps req false))
(defn preview-ontology-action [deps req] (run-ontology-action deps req true))

;; ---------------------------------------------------------------- 知识图谱
(defn knowledge-graph
  "GET /semantic/graph?focus=&depth=&source=release|workspace&terms=true"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [_]
      (let [{:strs [focus depth source terms]} (:query-params req)
            workspace? (= "workspace" source)
            id (when-not workspace? (release/active-id (:releases deps) tenant-id))
            snap (if workspace? (ws/snapshot query-fn) (when id (:snapshot (release/model-of (:releases deps) id))))
            g (graph/build snap)]
        (http/ok (merge (graph/view g {:focus (not-empty focus)
                                       :depth (min 3 (max 1 (or (some-> depth parse-long) 1)))
                                       :terms? (= "true" terms)})
                        {:source (if workspace? "workspace" "release")
                         :release_id id :version_label (when id (get-in snap [:release :version_label]))
                         :index (mapv #(select-keys % [:id :kind :label]) (:nodes g))
                         :health (graph/health g)}))))))
