(ns hongchuang.askdata.web.controllers.kb
  "知识库 API (05 §2.10)。管理与检索测试需要 kb.manage; 问数时的检索在 ask 里按用户可见范围进行。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.kb :as kb]
   [hongchuang.askdata.kb.suggest :as suggest]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http])
  (:import
   (java.io ByteArrayInputStream)
   (java.net URLEncoder)))

(defn- id-param [req] (parse-long (get-in req [:path-params :id])))
(defn- wait? [req] (= "true" (get-in req [:query-params "wait"])))

(defn list-documents [{:keys [query-fn] :as deps} req]
  (guarded deps req "kb.manage"
    (fn [_] (http/ok {:items (kb/list-docs deps)
                      :roles (mapv #(select-keys % [:code :name]) (query-fn :list-roles {:tenant_id kb/tenant-id}))}))))

(defn upload [deps req]
  (guarded deps req "kb.manage"
    (fn [u] (let [d (kb/upload! deps u (get-in req [:parameters :body]) (wait? req))]
              (if (wait? req) (http/created (str "/api/v1/kb/documents/" (:id d)) d) (http/accepted d))))))

(defn get-document [deps req]
  (guarded deps req "kb.manage" (fn [_] (http/ok (kb/get-doc deps (id-param req))))))

(defn update-document [deps req]
  (guarded deps req "kb.manage" (fn [u] (http/ok (kb/update! deps u (id-param req) (get-in req [:parameters :body]))))))

(defn delete-document [deps req]
  (guarded deps req "kb.manage" (fn [u] (http/ok (kb/delete! deps u (id-param req))))))

(defn reprocess [deps req]
  (guarded deps req "kb.manage"
    (fn [u] (let [d (kb/reprocess! deps u (id-param req) (wait? req))]
              (if (wait? req) (http/ok d) (http/accepted d))))))

(defn chunks [deps req]
  (guarded deps req "kb.manage"
    (fn [_] (http/ok {:items (kb/chunks deps (id-param req) (get-in req [:query-params "q"])
                                        (some-> (get-in req [:query-params "limit"]) parse-long))}))))

(defn download [deps req]
  (guarded deps req "kb.manage"
    (fn [_] (let [{:keys [file_name mime_type content]} (kb/file deps (id-param req))
                  enc (str/replace (URLEncoder/encode (str file_name) "UTF-8") "+" "%20")]
              {:status 200
               :headers {"Content-Type" (or mime_type "application/octet-stream")
                         "Content-Disposition" (str "attachment; filename*=UTF-8''" enc)}
               :body (ByteArrayInputStream. ^bytes content)}))))

(defn search [deps req]
  (guarded deps req "kb.manage" (fn [_] (http/ok (kb/search deps (get-in req [:parameters :body]))))))

(defn suggestions [deps req]
  (guarded deps req #{"kb.manage"}
    (fn [u] (if (contains? (:permissions u) "model.edit")
              (http/ok (suggest/suggest! deps (get-in req [:parameters :body])))
              (http/forbidden {:error {:code "auth.forbidden" :message "提取口径建议需要建模权限"}})))))

(defn apply-suggestions [deps req]
  (guarded deps req "model.edit" (fn [u] (http/ok (suggest/apply! deps u (get-in req [:parameters :body]))))))
