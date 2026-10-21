(ns hongchuang.askdata.admin
  "管理 (05 §2.7, 06 §3.9): 用户与角色、数据权限 (行级策略 / 指标授权 / 数据源授权) 与模拟、审计查询、问数运营。

  所有写操作记审计; 修改权限后立即生效 (问数每次都重新读取策略)。"
  (:require
   [buddy.hashers :as hashers]
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.plan.schema :as schema]
   [hongchuang.askdata.policy :as policy]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)
(def permissions ["ask" "sql.view" "export" "model.edit" "model.publish" "datasource.manage" "kb.manage" "policy.manage" "audit.read" "eval.run"])

(defn- fail [status code message] (throw (ex-info message {:status status :code code})))
(defn- ->json [x] (json/write-value-as-string x))
(defn- ->data [x] (if (and (string? x) (str/blank? x)) nil (ws/->data x)))
(defn- split [s] (vec (remove str/blank? (str/split (or s "") #","))))
(defn- text-array [xs] (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))

(defn- audit! [query-fn user action object-type id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type object-type
                     :object_id (some-> id str) :detail (->json detail) :trace_id nil}))

;; ---------------------------------------------------------------- 用户与角色
(defn list-users [query-fn]
  (mapv #(-> % (update :attributes ->data) (update :roles split)) (query-fn :list-users-admin {:tenant_id tenant-id})))

(defn list-roles [query-fn]
  (mapv #(update % :permissions split) (query-fn :list-roles {:tenant_id tenant-id})))

(defn- clean-attributes
  "属性: {键 → 字符串或字符串数组}; 数组去空去重。行级策略用 ${user.<键>} 引用。"
  [attrs]
  (into {} (for [[k v] attrs
                 :let [k (str/trim (name k))
                       v (if (sequential? v) (vec (distinct (remove str/blank? (map #(str/trim (str %)) v)))) (str/trim (str v)))]
                 :when (and (re-matches #"[a-z][a-z0-9_]{0,30}" k) (not= v "") (not= v []))]
             [k v])))

(defn- set-roles! [query-fn user-id role-codes]
  (let [known (set (map :code (list-roles query-fn)))]
    (when-let [bad (seq (remove known role-codes))] (fail 422 "admin.role" (str "角色不存在: " (str/join "、" bad))))
    (query-fn :clear-user-roles! {:user_id user-id})
    (doseq [r (distinct role-codes)] (query-fn :add-user-role! {:user_id user-id :tenant_id tenant-id :role r}))))

(defn save-user!
  "新建 (没有 id) 或修改用户。新建须给用户名与初始密码; 修改时密码留空表示不改。"
  [query-fn actor {:keys [id username display_name email password attributes roles status]}]
  (let [existing? (some? id)
        status (or status "active")
        self? (and existing? (= id (:id actor)))]
    ;; 先全部校验, 再写入
    (when (str/blank? display_name) (fail 422 "admin.user" "请填写姓名"))
    (when (empty? roles) (fail 422 "admin.user" "至少选择一个角色"))
    (when-not (#{"active" "disabled"} status) (fail 422 "admin.user" "状态须为 active 或 disabled"))
    (when (and self? (not= "active" status)) (fail 422 "admin.user" "不能停用自己"))
    (when (and self? (contains? (:roles actor) "admin") (not (some #{"admin"} roles)))
      (fail 422 "admin.user" "不能去掉自己的管理员角色"))
    (when (and (not (str/blank? password)) (< (count password) 8)) (fail 422 "admin.user" "密码至少 8 位"))
    (if existing?
      (when-not (query-fn :get-user {:id id}) (fail 404 "admin.user" "用户不存在"))
      (do (when-not (re-matches #"[a-z][a-z0-9_.]{1,31}" (str username))
            (fail 422 "admin.user" "用户名须为小写字母开头的 2–32 位字母、数字、下划线或点"))
          (when (str/blank? password) (fail 422 "admin.user" "请设置初始密码 (至少 8 位)"))
          (when (query-fn :get-user-by-username {:tenant_id tenant-id :username username})
            (fail 409 "admin.user_exists" (str "用户名已存在: " username)))))
    (let [attrs (->json (clean-attributes attributes))
          id (if existing?
               (do (query-fn :update-user! {:tenant_id tenant-id :id id :display_name (str/trim display_name) :email email
                                            :attributes attrs :status status})
                   (when-not (str/blank? password)
                     (query-fn :set-user-password! {:tenant_id tenant-id :id id :password_hash (hashers/derive password)}))
                   id)
               (:id (query-fn :insert-user! {:tenant_id tenant-id :username username :display_name (str/trim display_name)
                                             :email email :password_hash (hashers/derive password) :attributes attrs
                                             :status status})))]
      (set-roles! query-fn id roles)
      (audit! query-fn actor (if existing? "user.update" "user.create") "app_user" id
              {:username (:username (query-fn :get-user {:id id})) :roles roles :status status
               :attributes (clean-attributes attributes) :password_changed (not (str/blank? password))})
      (some #(when (= id (:id %)) %) (list-users query-fn)))))

(defn save-role! [query-fn actor {:keys [id code name permissions] :as role}]
  (when (str/blank? name) (fail 422 "admin.role" "请填写角色名称"))
  (when-let [bad (seq (remove (set hongchuang.askdata.admin/permissions) permissions))]
    (fail 422 "admin.role" (str "未知权限: " (str/join "、" bad))))
  (let [perms (text-array (distinct permissions))
        id (if id
             (do (when (and (= "admin" (:code (some #(when (= id (:id %)) %) (list-roles query-fn))))
                            (not (some #{"policy.manage"} permissions)))
                   (fail 422 "admin.role" "管理员角色必须保留 “权限管理” 权限"))
                 (query-fn :update-role! {:tenant_id tenant-id :id id :name (str/trim name) :permissions perms}) id)
             (do (when-not (re-matches #"[a-z][a-z0-9_]{1,30}" (str code)) (fail 422 "admin.role" "角色编码须为小写字母开头的 2–31 位字母、数字或下划线"))
                 (:id (query-fn :insert-role! {:tenant_id tenant-id :code code :name (str/trim name) :permissions perms}))))]
    (audit! query-fn actor "role.save" "role" id (select-keys role [:code :name :permissions]))
    (some #(when (= id (:id %)) %) (list-roles query-fn))))

;; ---------------------------------------------------------------- 数据权限
(defn policies [{:keys [query-fn releases]}]
  (let [model (some->> (rel/active-id releases tenant-id) (rel/model-of releases))]
    {:row_policies (mapv (fn [p] (-> p (update :scope ->data)
                                     (update :exempt_role_ids #(mapv parse-long (split %)))
                                     (assoc :dim_label (if model (rel/label model (:dim_ref p)) (:dim_ref p)))))
                         (query-fn :list-row-policies-admin {:tenant_id tenant-id}))
     :column_policies (mapv #(assoc % :dim_label (if model (rel/label model (:dim_ref %)) (:dim_ref %))
                                    :sensitive (when model (get-in model [:dimensions (:dim_ref %) :sensitive])))
                            (query-fn :list-column-policies-admin {:tenant_id tenant-id}))
     :sensitive_dimensions (if model
                             (vec (for [[ref d] (:dimensions model) :when (#{"mask" "deny"} (:sensitive d))]
                                    {:ref ref :label (:label d) :sensitive (:sensitive d)}))
                             [])
     :metric_grants (vec (query-fn :list-metric-grants-admin {:tenant_id tenant-id}))
     :datasource_grants (vec (query-fn :datasource-grants {:tenant_id tenant-id}))
     :datasources (mapv #(select-keys % [:code :name]) (query-fn :list-datasources {:tenant_id tenant-id}))
     :roles (list-roles query-fn)}))

(defn save-row-policy!
  "行级策略: 对某角色 (空 = 所有角色) 的问数自动加过滤 维度 op 取值; 取值写 ${user.<属性>} 或 JSON 数组字面量。"
  [{:keys [query-fn releases]} actor {:keys [id name role_id dim_ref op value_expr datasources exempt_role_ids enabled]}]
  (when (str/blank? name) (fail 422 "admin.policy" "请填写策略名称"))
  (when-not (#{"=" "in"} op) (fail 422 "admin.policy" "运算符须为 = 或 in"))
  (let [model (some->> (rel/active-id releases tenant-id) (rel/model-of releases))]
    (when (and model (not (rel/has-ref? model dim_ref))) (fail 422 "admin.policy" (str "生效版本里没有维度 " dim_ref))))
  (let [v (str/trim (str value_expr))]
    (when-not (or (re-matches #"\$\{user\.[a-z][a-z0-9_]*\}" v)
                  (try (sequential? (json/read-value v)) (catch Exception _ false)))
      (fail 422 "admin.policy" "取值须为 ${user.属性名} 或 JSON 数组, 如 [\"华东大区\"]"))
    (let [row {:tenant_id tenant-id :name (str/trim name) :role_id role_id :dim_ref dim_ref :op op :value_expr v
               :scope (->json (if (seq datasources) {:datasources (vec datasources)} {}))
               :exempt_role_ids (str "{" (str/join "," (map long exempt_role_ids)) "}")
               :enabled (if (nil? enabled) true (boolean enabled))}
          id (if id (do (query-fn :update-row-policy! (assoc row :id id)) id) (:id (query-fn :insert-row-policy! row)))]
      (audit! query-fn actor "policy.row.save" "row_policy" id (dissoc row :tenant_id))
      id)))

(defn delete-row-policy! [query-fn actor id]
  (query-fn :delete-row-policy! {:tenant_id tenant-id :id id})
  (audit! query-fn actor "policy.row.delete" "row_policy" id {}))

(defn save-column-policy!
  "列级策略: 某角色 (空 = 所有角色) 对某维度 allow / mask (结果脱敏) / deny (不能看)。同一 (角色, 维度) 只保留一条。"
  [{:keys [query-fn releases]} actor {:keys [id role_id dim_ref mode]}]
  (when-not (#{"allow" "mask" "deny"} mode) (fail 422 "admin.column_policy" "模式须为 allow / mask / deny"))
  (let [model (some->> (rel/active-id releases tenant-id) (rel/model-of releases))]
    (when-not (and model (get-in model [:dimensions dim_ref]))
      (fail 422 "admin.column_policy" (str "生效版本里没有维度 " dim_ref))))
  (let [row {:tenant_id tenant-id :role_id role_id :dim_ref dim_ref :mode mode}
        existing (:id (query-fn :find-column-policy row))
        _ (when (and existing (not= existing id))
            (fail 409 "admin.column_policy_exists" "这个角色对该维度已经有策略了, 请直接修改那一条"))
        id (if id (do (query-fn :update-column-policy! (assoc row :id id)) id)
               (:id (query-fn :insert-column-policy! row)))]
    (audit! query-fn actor "policy.column.save" "column_policy" id (dissoc row :tenant_id))
    id))

(defn delete-column-policy! [query-fn actor id]
  (query-fn :delete-column-policy! {:tenant_id tenant-id :id id})
  (audit! query-fn actor "policy.column.delete" "column_policy" id {}))

(defn add-metric-grant! [query-fn actor {:keys [role selector effect]}]
  (when-not (or (= "*" selector) (re-matches #"metric\.[a-z][a-z0-9_]*" (str selector)) (str/starts-with? (str selector) "tag:"))
    (fail 422 "admin.grant" "范围须为 *、metric.xxx 或 tag:标签"))
  (query-fn :add-metric-grant! {:tenant_id tenant-id :role role :selector selector :effect (or effect "allow")})
  (audit! query-fn actor "policy.metric_grant.add" "metric_grant" nil {:role role :selector selector :effect effect}))

(defn delete-metric-grant! [query-fn actor id]
  (query-fn :delete-metric-grant! {:tenant_id tenant-id :id id})
  (audit! query-fn actor "policy.metric_grant.delete" "metric_grant" id {}))

(defn set-datasource-grant! [query-fn actor {:keys [role datasource granted]}]
  (query-fn (if granted :add-datasource-grant! :remove-datasource-grant!) {:tenant_id tenant-id :role role :datasource datasource})
  (audit! query-fn actor (if granted "policy.datasource_grant.add" "policy.datasource_grant.remove") "datasource_grant" nil
          {:role role :datasource datasource}))

(defn simulate
  "以某用户身份理解一句问题 (不执行 SQL), 展示审批结果: 通过 (注入了哪些过滤) 或 拒绝 (原因)。"
  [{:keys [query-fn ai releases]} {:keys [user_id question]}]
  (let [user (or (ask/load-user query-fn user_id) (fail 404 "admin.user" "用户不存在"))
        release-id (or (rel/active-id releases tenant-id) (fail 409 "release.none" "还没有生效的语义模型版本"))
        model (rel/model-of releases release-id)
        {:keys [plan]} (ai/plan! ai {:tenant_id tenant-id :release_id release-id :question question :history []
                                     :today (str (ask/today)) :locale "zh-CN"})
        label #(rel/label model %)
        summary {:intent (:intent plan)
                 :metrics (mapv (comp label :ref) (:metrics plan))
                 :dimensions (mapv (comp label :ref) (:dimensions plan))
                 :filters (mapv #(str (label (:ref %)) " " (:op %) " " (str/join "、" (:values %))) (:filters plan))
                 :clarify (some-> (:clarify plan) :question)
                 :reject (some-> (:reject plan) :message)}
        decision (when (#{"metric_query" "detail_query"} (:intent plan))
                   (policy/approve model user (ask/load-policies query-fn tenant-id) plan))]
    {:user (select-keys user [:id :username :display_name :roles :attributes])
     :plan summary
     :decision (when decision
                 {:result (name (:decision decision))
                  :message (:message decision) :rule (:rule decision)
                  :injected (mapv #(assoc % :label (label (:ref %))) (:injected decision))
                  :injected_summary (policy/access-summary model decision)
                  :column_masks (mapv #(assoc % :label (label (:ref %))) (:column_masks decision))
                  :datasources (vec (:datasources decision))})}))

;; ---------------------------------------------------------------- 审计
(defn audit-log [query-fn {:keys [action actor_id object_id from to page size]}]
  (let [size (min 100 (max 10 (or size 30)))
        page (max 1 (or page 1))
        p {:tenant_id tenant-id :action (not-empty action) :actor_id actor_id :object_id (not-empty object_id)
           :from (not-empty from) :to (not-empty to)}]
    {:items (mapv #(update % :detail ->data) (query-fn :list-audit (assoc p :limit size :offset (* size (dec page)))))
     :total (:n (query-fn :count-audit p))
     :actions (mapv :action (query-fn :audit-action-names {:tenant_id tenant-id}))}))

;; ---------------------------------------------------------------- 问答追溯 (管理视角)
(defn run-trace
  "任一问答的完整追溯 (评测结果、问数运营、审计日志里点开): 提问人、版本与基准日、理解的计划 (带名称)、审批注入与脱敏、
  SQL (有 sql.view 才返回)、结果预览、回答、错误、理解过程、耗时、大模型调用、反馈与相关审计。查看他人问答记审计 run.view。"
  [{:keys [query-fn releases]} viewer id]
  (let [r (or (query-fn :get-run {:id id :tenant_id tenant-id}) (fail 404 "admin.run" "问答不存在"))
        u (query-fn :get-user {:id (:user_id r)})
        model (try (rel/model-of releases (:release_id r)) (catch Exception _ nil))
        approved-plan (->data (:plan_approved r))
        raw (->data (:plan_raw r))
        plan (or (:plan approved-plan) raw)
        refs (distinct (keep second (schema/plan-refs (or plan {}))))
        release (some #(when (= (:release_id r) (:id %)) %) (query-fn :list-releases {:tenant_id tenant-id}))]
    (when (not= (:id viewer) (:user_id r))
      (audit! query-fn viewer "run.view" "query_run" id {:owner (:username u)}))
    (cond-> {:id (:id r) :question (:question r) :normalized_question (:normalized_question r)
             :user {:id (:id u) :username (:username u) :display_name (:display_name u)}
             :status (:status r) :intent (:intent r) :created_at (:created_at r) :finished_at (:finished_at r)
             :release {:id (:release_id r) :version_label (:version_label release)} :as_of (str (:as_of r))
             :plan plan :clarify (:clarify raw) :reject (:reject raw)
             :approved (select-keys (:approved approved-plan) [:injected_filters :column_masks])
             :labels (into {} (for [ref refs] [ref (if model (rel/label model ref) ref)]))
             :evidence (->data (:evidence r)) :answer_text (:answer_text r) :chart_spec (->data (:chart_spec r))
             :doc_answer (->data (:doc_answer r))
             :result_preview (->data (:result_preview r)) :row_count (:row_count r) :truncated (:truncated r)
             :error (->data (:error r)) :timings (->data (:timings r)) :llm_calls (->data (:llm_calls r))
             :sql_text (:sql_text r) :sql_params (->data (:sql_params r))
             :feedback (some-> (query-fn :get-run-feedback {:run_id id}) (update :reasons split))
             :audit (:items (audit-log query-fn {:object_id id :size 50}))}
      (not (contains? (:permissions viewer) "sql.view")) (dissoc :sql_text :sql_params))))

;; ---------------------------------------------------------------- 问数运营
(defn problem-runs [query-fn {:keys [kind days open_only]}]
  (mapv (fn [r]
          (let [plan (->data (:plan_raw r))
                err (->data (:error r))]
            (-> (dissoc r :plan_raw :error)
                (update :reasons split)
                (assoc :reason (cond
                                 err (:message err)
                                 (= "clarified" (:status r)) (str "澄清: " (get-in plan [:clarify :question]))
                                 (= "rejected" (:status r)) (or (get-in plan [:reject :message]) (:answer_text r))
                                 :else nil)
                       :clarify_reason (get-in plan [:clarify :reason])
                       :reject_reason (get-in plan [:reject :reason])))))
        (query-fn :list-problem-runs {:tenant_id tenant-id :kind (or (not-empty kind) "all")
                                      :days (or days 30) :open_only (boolean open_only)})))

(defn review-feedback! [query-fn actor run-id status]
  (when-not (#{"open" "accepted" "dismissed"} status) (fail 422 "admin.feedback" "状态须为 open / accepted / dismissed"))
  (query-fn :set-feedback-review! {:run_id run-id :review_status status})
  (audit! query-fn actor "feedback.review" "query_run" run-id {:status status}))

(defn case-from-run!
  "把一次问答加为验收用例: 期望由建模师确认 (意图 + 指标), 基准日与提问人沿用原问答。"
  [query-fn actor {:keys [run_id code expect_intent expect_metrics title]}]
  (let [run (or (query-fn :get-run {:id run_id :tenant_id tenant-id}) (fail 404 "admin.run" "问答不存在"))
        user (query-fn :get-user {:id (:user_id run)})
        code (str/trim (str code))]
    (when-not (re-matches #"[A-Za-z][A-Za-z0-9_-]{1,19}" code) (fail 422 "admin.case" "用例编号须为字母开头的 2–20 位字母、数字、- 或 _"))
    (let [expect (cond-> {:intent expect_intent}
                   (seq expect_metrics) (assoc :plan {:metrics (vec expect_metrics)}))
          {:keys [id inserted]} (query-fn :upsert-eval-case!
                                          {:tenant_id tenant-id :code code :title (or (not-empty title) "来自问数运营") :question (:question run)
                                           :as_user (:username user) :as_of (str (:as_of run)) :history (->json [])
                                           :expected_intent expect_intent :expect (->json expect) :golden_sql nil
                                           :golden_datasource nil :tolerance 0.0001 :compare (->json {}) :tags "{\"ops\"}"})]
      (query-fn :set-feedback-review! {:run_id run_id :review_status "accepted"})
      (audit! query-fn actor "eval.case_from_run" "eval_case" id {:run_id run_id :code code})
      {:id id :code code :created inserted})))
