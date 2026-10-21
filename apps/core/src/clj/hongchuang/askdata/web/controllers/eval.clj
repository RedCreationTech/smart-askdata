(ns hongchuang.askdata.web.controllers.eval
  "评测 API (05 §2.8): 需要 eval.run 权限。"
  (:require
   [hongchuang.askdata.eval :as ev]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn- id-param [req] (parse-long (get-in req [:path-params :id])))

(defn list-cases [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run" (fn [_] (http/ok {:items (ev/list-cases query-fn)}))))

(defn import-cases [deps req]
  (guarded deps req "eval.run"
    (fn [u] (let [{:keys [yaml demo]} (get-in req [:parameters :body])]
              (http/ok (ev/import-cases! deps u (if demo (ev/demo-cases-text) yaml)))))))

(defn update-case [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run"
    (fn [_]
      (query-fn :set-eval-case-enabled! {:tenant_id ev/tenant-id :id (id-param req)
                                         :enabled (boolean (get-in req [:parameters :body :enabled]))})
      (http/ok {:id (id-param req)}))))

(defn delete-case [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run"
    (fn [_]
      (query-fn :delete-eval-case! {:tenant_id ev/tenant-id :id (id-param req)})
      (http/no-content))))

(defn list-runs [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run" (fn [_] (http/ok {:items (ev/list-runs query-fn)}))))

(defn start-run [deps req]
  (guarded deps req "eval.run" (fn [u] (http/created "/api/v1/eval/runs" (ev/start! deps u (get-in req [:parameters :body]))))))

(defn get-run [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run" (fn [_] (http/ok (ev/get-run query-fn (id-param req))))))
