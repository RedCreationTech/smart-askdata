(ns hongchuang.askdata.web.controllers.federation
  "跨源逻辑视图 API (智治引擎 M4, 指标4)。

  查看与查询需要 ask; 新建/编辑/删除/校验/试算需要 model.edit。
  数据源授权在 Core 服务层按当前用户角色校验。"
  (:require
   [hongchuang.askdata.federation :as fed]
   [hongchuang.askdata.pipeline :as pipe]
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

(defn publish-view
  "把已保存逻辑视图冻结成一个单入口编排并发布数据 API；复用既有令牌、策略重算、审计和 OpenAPI。"
  [{:keys [query-fn] :as deps} req]
  (guarded deps req "model.edit"
    (fn [u]
      (let [v (fed/get-one deps u (id-param req))
            body (get-in req [:parameters :body])
            base-code (subs (str (:code v)) 0 (min 18 (count (str (:code v)))))
            code (str "view_" base-code "_" (:id v))
            params (mapv (fn [p] {:name p :type "string" :description (str "逻辑视图参数 $" p)}) (:params v))
            graph {:nodes [{:id "view" :type "logical_view" :x 80 :y 100
                            :config {:view_id (:id v) :view_code (:code v)
                                     :sql (:sql v) :sources (:sources v)}}
                           {:id "out" :type "output" :x 420 :y 100 :config {:params params}}]
                   :edges [{:id "e1" :source "view" :target "out"}]}
            existing (query-fn :get-data-pipeline-by-code {:tenant_id 1 :code code})
            pipeline (if existing
                       (pipe/update! deps u (:id existing)
                                     {:name (str (:name v) " · API") :description (:description v)
                                      :graph graph :status "active"})
                       (pipe/create! deps u {:code code :name (str (:name v) " · API")
                                             :description (:description v) :graph graph :status "active"}))
            api (pipe/publish! deps u (:id pipeline)
                               {:slug (or (:slug body) (:code v))
                                :name (or (:name body) (:name v))
                                :description (or (:description body) (:description v))
                                :max_rows (or (:max_rows body) (:max_rows v))
                                :timeout_ms (or (:timeout_ms body) (:timeout_ms v))})]
        (http/ok (assoc api :source {:kind "logical_view" :id (:id v) :code (:code v)}))))))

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
