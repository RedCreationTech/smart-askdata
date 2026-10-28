(ns hongchuang.askdata.graphmine
  "图关系挖掘 (智治引擎 M5, 指标5)。

  按当前用户的数据源授权选择 Neo4j 数据源, 提供图概览、实体检索、邻居展开、
  最短路径、社区发现与只读 Cypher; 实际图算法在 AI Plane 执行。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.semantic.ontology :as ont]
   [jsonista.core :as json]))

(def tenant-id 1)

(defn- fail [status code message]
  (throw (ex-info message {:status status :code code})))

(defn- ->json [x] (json/write-value-as-string x))

(defn- clamp [x lo hi default]
  (let [n (try (long (or x default)) (catch Exception _ default))]
    (max lo (min hi n))))

(defn- audit! [query-fn user action code detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "datasource"
                     :object_id (str code) :detail (->json detail) :trace_id nil}))

(defn- allowed-sources [query-fn user]
  (let [grants (:datasource-grants (ask/load-policies query-fn tenant-id))]
    (set (mapcat #(get grants %) (:roles user)))))

(defn- datasource-index [query-fn]
  (into {} (map (juxt :code identity)) (query-fn :list-datasource-cards {:tenant_id tenant-id})))

(defn- conn-map [d]
  (try (json/read-value (:conn d) json/keyword-keys-object-mapper)
       (catch Exception _ {})))

(defn- check-source! [query-fn user code]
  (when (str/blank? (str code))
    (fail 422 "graph.datasource_required" "请选择 Neo4j 数据源"))
  (let [d (get (datasource-index query-fn) code)]
    (when-not d (fail 422 "graph.datasource_unknown" (str "数据源不存在: " code)))
    (when (= "disabled" (:status d)) (fail 422 "graph.datasource_disabled" (str "数据源已停用: " code)))
    (when-not (= "neo4j" (:type d))
      (fail 422 "graph.not_neo4j" (str "数据源 " code " 不是 Neo4j 图数据库")))
    (when-not (contains? (allowed-sources query-fn user) code)
      (fail 403 "graph.datasource_forbidden" (str "没有数据源 " code " 的访问权限")))
    code))

(defn list-datasources [{:keys [query-fn]} user]
  (let [allowed (allowed-sources query-fn user)]
    (->> (query-fn :list-datasource-cards {:tenant_id tenant-id})
         (filter #(and (= "neo4j" (:type %)) (= "active" (:status %)) (contains? allowed (:code %))))
         (map (fn [d]
                (let [c (conn-map d)]
                  {:code (:code d) :name (:name d)
                   :uri (or (:uri c) (str "bolt://" (:host c "localhost") ":" (:port c 7687)))
                   :last_checked_at (:last_checked_at d)})))
         vec)))

(defn overview [{:keys [query-fn ai]} user {:keys [datasource]}]
  (check-source! query-fn user datasource)
  {:datasource datasource :overview (ai/graph-overview! ai {:datasource datasource})})

(defn search [{:keys [query-fn ai]} user {:keys [datasource label keyword limit]}]
  (check-source! query-fn user datasource)
  (let [out (ai/graph-search! ai {:datasource datasource :label (or label "") :keyword (or keyword "")
                                  :limit (clamp limit 1 200 20)})]
    (audit! query-fn user "graph.search" datasource {:label label :keyword keyword :count (count (:items out))})
    out))

(defn neighbors [{:keys [query-fn ai]} user {:keys [datasource node_id depth limit]}]
  (when (str/blank? (str node_id)) (fail 422 "graph.node_required" "请选择要展开的节点"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-neighbors! ai {:datasource datasource :node_id node_id
                                     :depth (clamp depth 1 3 1) :limit (clamp limit 1 2000 300)})]
    (audit! query-fn user "graph.neighbors" datasource
            {:node_id node_id :depth depth :nodes (count (:nodes out)) :edges (count (:edges out))})
    out))

(defn shortest-path [{:keys [query-fn ai]} user {:keys [datasource from_id to_id max_depth]}]
  (when (or (str/blank? (str from_id)) (str/blank? (str to_id)))
    (fail 422 "graph.path_endpoints_required" "请选择起点和终点"))
  (when (= from_id to_id) (fail 422 "graph.path_same_node" "起点和终点不能是同一个节点"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-path! ai {:datasource datasource :from_id from_id :to_id to_id
                                :max_depth (clamp max_depth 1 10 10)})]
    (audit! query-fn user "graph.shortest_path" datasource
            {:from_id from_id :to_id to_id :found (:found out) :length (:length out)})
    out))

(defn communities [{:keys [query-fn ai]} user {:keys [datasource label limit min_size]}]
  (check-source! query-fn user datasource)
  (let [out (ai/graph-communities! ai {:datasource datasource :label (or label "")
                                       :limit (clamp limit 10 2000 600) :min_size (clamp min_size 1 100 2)})]
    (audit! query-fn user "graph.communities" datasource
            {:label label :communities (count (:communities out)) :modularity (:modularity out)
             :elapsed_ms (:elapsed_ms out)})
    out))

(defn writeback-ontology!
  "挖掘 → 治理联动 (指标5 加分项 5-C1): 用同一组参数在服务端重新取图, 把节点标签与关系类型
  登记为本体草稿。不接受前端传来的节点/边, 避免把伪造的来源写进治理模型; 已存在的对象跳过,
  重复点击幂等, 也不覆盖人工编辑过的定义。"
  [{:keys [query-fn ai] :as deps} user
   {:keys [datasource mode node_id depth limit from_id to_id max_depth label min_size] :as _req}]
  (check-source! query-fn user datasource)
  (let [mode (keyword (or mode "neighbors"))
        graph (case mode
                :neighbors (do (when (str/blank? (str node_id)) (fail 422 "graph.node_required" "请选择要展开的节点"))
                               (ai/graph-neighbors! ai {:datasource datasource :node_id (str node_id)
                                                        :depth (clamp depth 1 3 1)
                                                        :limit (clamp limit 1 2000 600)}))
                :shortest_path (do (when (or (str/blank? (str from_id)) (str/blank? (str to_id)))
                                     (fail 422 "graph.path_endpoints_required" "请选择起点和终点"))
                                   (ai/graph-path! ai {:datasource datasource :from_id (str from_id)
                                                       :to_id (str to_id) :max_depth (clamp max_depth 1 10 10)}))
                :communities (ai/graph-communities! ai {:datasource datasource :label (or label "")
                                                        :limit (clamp limit 10 2000 600)
                                                        :min_size (clamp min_size 1 100 2)})
                (fail 422 "graph.writeback_mode" "回写只支持 neighbors / shortest_path / communities"))
        discovery (cond-> {:mode (name mode) :nodes (count (:nodes graph)) :edges (count (:edges graph))}
                    (= :neighbors mode) (assoc :node_id (str node_id) :depth (clamp depth 1 3 1))
                    (= :shortest_path mode) (assoc :from_id (str from_id) :to_id (str to_id)
                                                   :max_depth (clamp max_depth 1 10 10))
                    (= :communities mode) (assoc :label (or (some-> label str not-empty) "全部节点")
                                                 :min_size (clamp min_size 1 100 2)))
        out (ont/writeback-from-graph! deps user datasource (:nodes graph) (:edges graph) discovery)]
    (audit! query-fn user "graph.writeback_ontology" datasource
            (assoc (select-keys out [:count :entities :relationships :candidates])
                   :mode (name mode) :skipped (count (:skipped out))))
    (assoc out :datasource datasource :mode (name mode))))

(defn run-cypher [{:keys [query-fn ai]} user {:keys [datasource cypher params limit]}]
  (when (str/blank? (str cypher)) (fail 422 "graph.cypher_empty" "请输入 Cypher"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-cypher! ai {:datasource datasource :cypher cypher :params (or params {})
                                  :limit (clamp limit 1 1000 200)})]
    (audit! query-fn user "graph.cypher" datasource
            {:cypher (subs (str cypher) 0 (min 500 (count (str cypher))))
             :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)})
    out))
