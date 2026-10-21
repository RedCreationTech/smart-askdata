(ns hongchuang.askdata.web.controllers.askdata
  "Core API 控制器 (05 §2)。"
  (:require
   [buddy.hashers :as hashers]
   [clojure.set]
   [clojure.string :as str]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.semantic.terms :as terms]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.web.sse :as sse]
   [jsonista.core :as json]
   [ring.util.http-response :as http]))

(def tenant-id ask/tenant-id)

(defn- ->data [x]
  (cond
    (nil? x) nil
    (string? x) (json/read-value x json/keyword-keys-object-mapper)
    (instance? org.postgresql.util.PGobject x) (->data (.getValue ^org.postgresql.util.PGobject x))
    :else x))

(defn- err [status code message]
  {:status status :body {:error {:code code :message message}}})

(defn current-user [{:keys [query-fn]} req]
  (when-let [id (get-in req [:session :identity :id])]
    (ask/load-user query-fn id)))

(defn- with-user [deps req f]
  (if-let [u (current-user deps req)]
    (f u)
    (err 401 "auth.required" "请先登录")))

(defn- has-perm? [user p] (contains? (:permissions user) p))

;; ---------------------------------------------------------------- 认证
(defn login [{:keys [query-fn]} {{{:keys [username password]} :body} :parameters :as req}]
  (let [u (query-fn :get-user-by-username {:tenant_id tenant-id :username username})]
    (if (and u (= "active" (:status u)) (:password_hash u) (hashers/check password (:password_hash u)))
      (do (query-fn :touch-login! {:id (:id u)})
          (query-fn :audit! {:tenant_id tenant-id :actor_id (:id u) :action "login" :object_type "user"
                             :object_id (str (:id u)) :detail "{}" :trace_id nil})
          (-> (http/ok {:id (:id u) :display_name (:display_name u)})
              (assoc :session (assoc (:session req) :identity {:id (:id u)}))))
      (err 401 "auth.invalid" "用户名或密码错误"))))

(defn logout [_ req]
  (-> (http/no-content) (assoc :session (dissoc (:session req) :identity))))

(defn me [deps req]
  (with-user deps req
    (fn [u] (http/ok {:id (:id u) :username (:username u) :display_name (:display_name u)
                      :roles (sort (:roles u)) :permissions (sort (:permissions u))
                      :attributes (:attributes u)}))))

;; ---------------------------------------------------------------- 对话
(defn list-conversations [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u] (http/ok {:items (query-fn :list-conversations {:tenant_id tenant-id :user_id (:id u)})}))))

(defn create-conversation [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [id (ask/new-id "conv")]
        (query-fn :create-conversation! {:id id :tenant_id tenant-id :user_id (:id u)
                                         :title (get-in req [:parameters :body :title])})
        (http/created (str "/api/v1/conversations/" id) {:id id})))))

(defn- own-conversation [query-fn user id]
  (let [c (query-fn :get-conversation {:id id :tenant_id tenant-id})]
    (when (and c (= (:user_id c) (:id user))) c)))

(defn- run-view [r]
  (-> r
      (update :plan_approved #(:plan (->data %)))
      (update :chart_spec ->data)
      (update :result_preview ->data)
      (update :error ->data)
      (update :doc_answer ->data)
      (clojure.set/rename-keys {:plan_approved :plan})))

(defn conversation-runs [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [id (get-in req [:path-params :id])]
        (if (own-conversation query-fn u id)
          (http/ok {:items (mapv run-view (query-fn :runs-by-conversation {:conversation_id id}))})
          (err 404 "not_found" "对话不存在"))))))

(defn ask [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [id (get-in req [:path-params :id])
            {:keys [question]} (get-in req [:parameters :body])]
        (cond
          (not (has-perm? u "ask")) (err 403 "auth.forbidden" "没有问数权限")
          (not (own-conversation query-fn u id)) (err 404 "not_found" "对话不存在")
          (str/blank? question) (err 400 "request.invalid" "问题不能为空")
          :else (sse/stream (fn [emit!] (ask/ask! deps u {:conversation-id id :question (str/trim question)} emit!))))))))

(defn get-run [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [r (query-fn :get-run {:id (get-in req [:path-params :id]) :tenant_id tenant-id})]
        (if (and r (= (:user_id r) (:id u)))
          (http/ok (cond-> (-> r
                               (update :plan_raw ->data) (update :plan_approved ->data) (update :evidence ->data)
                               (update :sql_params ->data) (update :result_preview ->data) (update :chart_spec ->data)
                               (update :error ->data) (update :timings ->data) (update :llm_calls ->data))
                     (not (has-perm? u "sql.view")) (dissoc :sql_text :sql_params)))
          (err 404 "not_found" "记录不存在"))))))

(defn rerun
  "修改口径 / 回应澄清: 在原计划 (或澄清的 partial_plan) 上合并 plan_patch 后直接执行, 不再调用模型。"
  [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [r (query-fn :get-run {:id (get-in req [:path-params :id]) :tenant_id tenant-id})
            patch (get-in req [:parameters :body :plan_patch])]
        (if-not (and r (= (:user_id r) (:id u)))
          (err 404 "not_found" "记录不存在")
          (let [raw  (->data (:plan_raw r))
                base (if (= "clarify" (:intent raw))
                       (get-in raw [:clarify :partial_plan])
                       (or (:plan (->data (:plan_approved r))) raw))
                plan (-> (ask/apply-patch base patch)
                         (assoc :intent (or (:intent patch) (if (= "clarify" (:intent base)) "metric_query" (:intent base "metric_query"))))
                         (dissoc :clarify :reject))]
            ;; 回应 “指标库里没有这个说法” 的澄清: 生成待审核的同义词建议 (建模师在同义词页采纳后发布生效)
            (when (= "clarify" (:intent raw))
              (terms/suggest-from-choice! query-fn u raw patch))
            (sse/stream (fn [emit!] (ask/ask! deps u {:conversation-id (:conversation_id r) :question (:question r)
                                                      :parent-run-id (:id r) :plan-override plan} emit!)))))))))

(defn feedback [{:keys [query-fn] :as deps} req]
  (with-user deps req
    (fn [u]
      (let [{:keys [rating reasons comment]} (get-in req [:parameters :body])]
        (query-fn :insert-feedback! {:run_id (get-in req [:path-params :id]) :user_id (:id u) :rating rating
                                     :reasons (str "{" (str/join "," (map #(str "\"" % "\"") reasons)) "}")
                                     :comment comment})
        (http/no-content)))))

;; ---------------------------------------------------------------- 语义模型 (只读)
(defn list-releases [{:keys [query-fn] :as deps} req]
  (with-user deps req (fn [_] (http/ok {:items (mapv #(update % :eval_summary ->data)
                                                     (query-fn :list-releases {:tenant_id tenant-id}))}))))

(defn catalog
  "当前生效 Release 的指标目录 (问数工作台右侧面板)。"
  [{:keys [releases] :as deps} req]
  (with-user deps req
    (fn [_]
      (let [id (rel/active-id releases tenant-id)
            m  (rel/model-of releases id)]
        (http/ok {:release_id id
                  :metrics (->> (vals (:metrics m))
                                (map #(select-keys % [:ref :label :definition_text :tags :owner]))
                                (sort-by :ref))})))))
