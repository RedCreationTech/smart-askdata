(ns hongchuang.askdata.web.controllers.pipeline
  "拖拽编排与数据 API 控制器 (智治引擎 M6, 指标6)。

  内部管理接口在 /v1 下, 需要登录; 编辑/发布需要 model.edit, 查看/试算需要 ask。
  对外接口 /open 不带会话, 靠发布时生成的 Bearer 令牌鉴权, 只读。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.pipeline :as pipe]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn- id-param [req] (parse-long (get-in req [:path-params :id])))

;; ---------------------------------------------------------------- 编排
(defn list-pipelines [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok {:items (pipe/list-all deps u)}))))

(defn get-pipeline [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (pipe/get-one deps u (id-param req))))))

(defn create-pipeline [deps req]
  (guarded deps req "model.edit"
           (fn [u]
             (let [p (pipe/create! deps u (get-in req [:parameters :body]))]
               (http/created (str "/api/v1/pipelines/" (:id p)) p)))))

(defn update-pipeline [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/update! deps u (id-param req) (get-in req [:parameters :body]))))))

(defn delete-pipeline [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/delete! deps u (id-param req))))))

(defn preview [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/preview deps u (get-in req [:parameters :body]))))))

(defn run-saved [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (pipe/run-saved deps u (id-param req) (get-in req [:parameters :body]))))))

(defn get-schedule [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok {:schedule (pipe/get-schedule deps u (id-param req))}))))

(defn save-schedule [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/save-schedule! deps u (id-param req)
                                                 (get-in req [:parameters :body]))))))

(defn delete-schedule [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/delete-schedule! deps u (id-param req))))))

;; ---------------------------------------------------------------- 数据 API 管理
(defn lineage-detail [deps req]
  (guarded deps req "ask"
    (fn [user]
      (let [{:keys [kind id]} (:path-params req)]
        (http/ok (pipe/lineage-detail deps user kind (if (= kind "table") id (parse-long id))))))))

(defn lineage-records [deps req]
  (guarded deps req "ask" (fn [user] (http/ok (pipe/lineage-records deps user (get-in req [:path-params :kind])
                                                                     (id-param req) (get-in req [:parameters :body]))))))

(defn assets [deps req]
  (guarded deps req "ask" (fn [user] (http/ok {:items (pipe/asset-catalog deps user)}))))

(defn list-apis [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok {:items (pipe/list-apis deps u)}))))

(defn get-api [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (pipe/get-api deps u (id-param req))))))

(defn publish [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/publish! deps u (id-param req) (get-in req [:parameters :body]))))))

(defn rotate-token [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/rotate-token! deps u (id-param req))))))

(defn set-api-status [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (pipe/set-api-status! deps u (id-param req)
                                                  (get-in req [:parameters :body :status]))))))

;; ---------------------------------------------------------------- 对外 (无会话)
(defn- public
  "把服务层的 ex-info {:status :code} 转成 JSON 错误; 未预期异常继续上抛。"
  [f]
  (try
    (f)
    (catch clojure.lang.ExceptionInfo e
      (let [{:keys [status code]} (ex-data e)]
        (if status
          {:status status :body {:error {:code code :message (ex-message e)}}}
          (throw e))))))

(defn- bearer [req]
  (let [h (or (get-in req [:headers "authorization"])
              (get-in req [:headers "Authorization"]) "")]
    (when (str/starts-with? (str/lower-case h) "bearer ")
      (str/trim (subs h 7)))))

(defn- request-body [req]
  (let [body (or (get-in req [:parameters :body]) (:body req))]
    (if (map? body) body {})))

(defn- merged-params [req]
  (let [q (:query-params req)
        q (into {} (remove (fn [[k _]] (#{"limit" "format" "offset" "sort_by" "sort_order"} k)) q))
        body (request-body req)
        b (cond
            (and (map? body) (map? (:params body))) (:params body)
            (map? body) (apply dissoc body [:limit :format :offset :sort_by :sort_order
                                           "limit" "format" "offset" "sort_by" "sort_order"])
            :else {})]
    (merge q b)))

(defn- call-options [req]
  {:slug (get-in req [:path-params :slug])
   :method (some-> (:request-method req) name str/lower-case)
   :token (bearer req)
   :params (merged-params req)
   :limit (some-> (or (get-in req [:query-params "limit"])
                      (get (request-body req) :limit))
                  str parse-long)
   :format (or (get-in req [:query-params "format"])
               (get (request-body req) :format))
   :offset (or (get-in req [:query-params "offset"]) (get (request-body req) :offset) 0)
   :sort_by (or (get-in req [:query-params "sort_by"]) (get (request-body req) :sort_by))
   :sort_order (or (get-in req [:query-params "sort_order"]) (get (request-body req) :sort_order) "asc")})

(defn- call-response [deps req caller]
  (let [{:keys [slug] :as opts} (call-options req)
        out (pipe/call-published! deps opts caller)]
    (if-let [csv (:csv out)]
      {:status 200
       :headers {"Content-Type" "text/csv; charset=utf-8"
                 "Content-Disposition" (str "attachment; filename=\"" slug ".csv\"")
                 "Cache-Control" "no-store"}
       :body csv}
      {:status 200 :headers {"Cache-Control" "no-store"} :body (dissoc out :csv)})))

(defn open-api [deps req]
  (public #(call-response deps req nil)))

(defn account-api [deps req]
  (guarded deps req "ask" #(call-response deps req %)))

(defn account-docs [deps req]
  (guarded deps req "ask"
           (fn [u] {:status 200 :headers {"Content-Type" "text/html; charset=utf-8" "Cache-Control" "no-store"}
                    :body (pipe/account-docs deps u (get-in req [:path-params :slug]))})))

(defn open-docs [deps _req]
  (public
   (fn []
     {:status 200
      :headers {"Content-Type" "text/html; charset=utf-8" "Cache-Control" "no-store"}
      :body (pipe/docs-html deps)})))

(defn open-openapi [deps _req]
  (public
   (fn [] (http/ok (pipe/openapi deps "/")))))
