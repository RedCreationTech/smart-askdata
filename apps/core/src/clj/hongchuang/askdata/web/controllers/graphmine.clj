(ns hongchuang.askdata.web.controllers.graphmine
  "图关系挖掘 API (智治引擎 M5, 指标5)。

  浏览/检索/路径/社区/关系模式发现需要 ask; 自定义只读 Cypher 与挖掘结果回写本体需要 model.edit。  数据源授权在 Core 服务层按当前用户角色校验。"
  (:require
   [hongchuang.askdata.graphmine :as gm]
   [hongchuang.askdata.web.controllers.semantic :refer [guarded]]
   [ring.util.http-response :as http]))

(defn datasources [{:keys [query-fn] :as deps} req]
  (guarded deps req "ask" (fn [u] (http/ok {:items (gm/list-datasources deps u)}))))

(defn overview [deps req]
  (guarded deps req "ask" (fn [u] (http/ok (gm/overview deps u (get-in req [:parameters :body]))))))

(defn search [deps req]
  (guarded deps req "ask" (fn [u] (http/ok (gm/search deps u (get-in req [:parameters :body]))))))

(defn neighbors [deps req]
  (guarded deps req "ask" (fn [u] (http/ok (gm/neighbors deps u (get-in req [:parameters :body]))))))

(defn shortest-path [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (gm/shortest-path deps u (get-in req [:parameters :body]))))))

(defn all-paths [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (gm/all-paths deps u (get-in req [:parameters :body]))))))

(defn patterns [deps req]
  (guarded deps req "ask"
           (fn [u] (http/ok (gm/patterns deps u (get-in req [:parameters :body]))))))

(defn writeback [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (gm/writeback! deps u (get-in req [:parameters :body]))))))

(defn communities [deps req]  (guarded deps req "ask"
           (fn [u] (http/ok (gm/communities deps u (get-in req [:parameters :body]))))))

(defn run-cypher [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (gm/run-cypher deps u (get-in req [:parameters :body]))))))

(defn ontology-writeback [deps req]
  (guarded deps req "model.edit"
           (fn [u] (http/ok (gm/writeback-ontology! deps u (get-in req [:parameters :body]))))))
