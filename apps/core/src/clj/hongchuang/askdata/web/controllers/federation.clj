(ns hongchuang.askdata.web.controllers.federation
  "跨源逻辑视图 API (智治引擎 M4, 指标4)。

  查看与查询需要 ask; 新建/编辑/删除/校验/试算需要 model.edit。
  数据源授权在 Core 服务层按当前用户角色校验。"
  (:require
   [hongchuang.askdata.federation :as fed]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn- id-param [req] (parse-long (get-in req [:path-params :id])))

(defn list-views [{:keys [query-fn] :as deps} req]
  (guarded deps req "ask" (fn [u] (http/ok {:items (fed/list-all deps u)}))))

(defn get-view [deps req]
  (guarded deps req "ask" (fn [u] (http/ok (fed/get-one deps u (id-param req))))))

(defn create-view [deps req]
  (guarded deps req "model.edit"
    (fn [u] (let [v (fed/create! deps u (get-in req [:parameters :body]))]
              (http/created (str "/api/v1/federation/views/" (:id v)) v)))))

(defn update-view [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (fed/update! deps u (id-param req) (get-in req [:parameters :body]))))))

(defn delete-view [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (fed/delete! deps u (id-param req))))))

(defn query-view [deps req]
  (guarded deps req "ask"
    (fn [u] (http/ok (fed/query-view deps u (id-param req) (get-in req [:parameters :body]))))))

(defn validate-sql [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (fed/validate-sql deps u (get-in req [:parameters :body]))))))

(defn preview [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (fed/preview deps u (get-in req [:parameters :body]))))))

(defn catalog [deps req]
  (guarded deps req "ask" (fn [u] (http/ok (fed/catalog deps u)))))

(defn generate [deps req]
  (guarded deps req "model.edit"
    (fn [u] (http/ok (fed/generate deps u (get-in req [:parameters :body]))))))