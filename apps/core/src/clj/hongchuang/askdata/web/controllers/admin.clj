(ns hongchuang.askdata.web.controllers.admin
  "管理 API (05 §2.7)。用户/角色/数据权限需要 policy.manage, 审计需要 audit.read, 问数运营需要 eval.run。"
  (:require
   [hongchuang.askdata.admin :as adm]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn- body [req] (get-in req [:parameters :body]))
(defn- id-param [req] (some-> (get-in req [:path-params :id]) parse-long))
(defn- q [req k] (not-empty (get-in req [:query-params k])))

(defn users [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage"
    (fn [_] (http/ok {:items (adm/list-users query-fn) :roles (adm/list-roles query-fn) :permissions adm/permissions}))))

(defn save-user [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage"
    (fn [u] (http/ok (adm/save-user! query-fn u (cond-> (body req) (id-param req) (assoc :id (id-param req))))))))

(defn save-role [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage"
    (fn [u] (http/ok (adm/save-role! query-fn u (cond-> (body req) (id-param req) (assoc :id (id-param req))))))))

(defn policies [deps req]
  (guarded deps req "policy.manage" (fn [_] (http/ok (adm/policies deps)))))

(defn save-row-policy [deps req]
  (guarded deps req "policy.manage"
    (fn [u] (http/ok {:id (adm/save-row-policy! deps u (cond-> (body req) (id-param req) (assoc :id (id-param req))))}))))

(defn delete-row-policy [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage" (fn [u] (adm/delete-row-policy! query-fn u (id-param req)) (http/no-content))))

(defn save-column-policy [deps req]
  (guarded deps req "policy.manage"
    (fn [u] (http/ok {:id (adm/save-column-policy! deps u (cond-> (body req) (id-param req) (assoc :id (id-param req))))}))))

(defn delete-column-policy [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage" (fn [u] (adm/delete-column-policy! query-fn u (id-param req)) (http/no-content))))

(defn add-metric-grant [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage" (fn [u] (adm/add-metric-grant! query-fn u (body req)) (http/ok {}))))

(defn delete-metric-grant [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage" (fn [u] (adm/delete-metric-grant! query-fn u (id-param req)) (http/no-content))))

(defn set-datasource-grant [{:keys [query-fn] :as deps} req]
  (guarded deps req "policy.manage" (fn [u] (adm/set-datasource-grant! query-fn u (body req)) (http/ok {}))))

(defn simulate [deps req]
  (guarded deps req "policy.manage" (fn [_] (http/ok (adm/simulate deps (body req))))))

(defn audit [{:keys [query-fn] :as deps} req]
  (guarded deps req "audit.read"
    (fn [_] (http/ok (adm/audit-log query-fn {:action (q req "action") :actor_id (some-> (q req "actor_id") parse-long)
                                               :object_id (q req "object_id") :from (q req "from") :to (q req "to")
                                               :page (some-> (q req "page") parse-long) :size (some-> (q req "size") parse-long)})))))

(defn problem-runs [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run"
    (fn [_] (http/ok {:items (adm/problem-runs query-fn {:kind (q req "kind") :days (some-> (q req "days") parse-long)
                                                         :open_only (= "true" (q req "open_only"))})}))))

(defn run-trace [deps req]
  (guarded deps req #{"eval.run" "audit.read"}
    (fn [u] (http/ok (adm/run-trace deps u (get-in req [:path-params :id]))))))

(defn review-feedback [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run"
    (fn [u] (adm/review-feedback! query-fn u (get-in req [:path-params :id]) (:status (body req))) (http/ok {}))))

(defn case-from-run [{:keys [query-fn] :as deps} req]
  (guarded deps req "eval.run" (fn [u] (http/ok (adm/case-from-run! query-fn u (body req))))))
