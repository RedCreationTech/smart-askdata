(ns hongchuang.askdata.fixtures
  "测试共用: 读取仓库中的 Demo 语义模型与契约样例。"
  (:require
   [clojure.java.io :as io]
   [hongchuang.askdata.semantic.release :as rel]
   [jsonista.core :as json]))

(def repo-root (-> (io/file ".") .getCanonicalFile .getParentFile .getParentFile))

(defn read-json [rel-path]
  (json/read-value (io/file repo-root rel-path) json/keyword-keys-object-mapper))

(def demo (delay (read-json "demo/semantic_model.json")))

(defn demo-model [] (rel/index-model 1 (dissoc @demo :security)))

(defn demo-policies
  "把 semantic_model.json 的 security 段转换成 policy/approve 需要的结构 (与 seed 写库后读出的结构一致)。"
  []
  (let [{:keys [datasource_grants metric_grants row_policies]} (:security @demo)]
    {:datasource-grants (into {} (map (fn [[k v]] [(name k) (set v)])) datasource_grants)
     :metric-grants (into [{:role "admin" :selector "*" :effect "allow"}
                           {:role "modeler" :selector "*" :effect "allow"}]
                          (map #(select-keys % [:role :selector :effect]) metric_grants))
     :row-policies (vec (map-indexed (fn [i p] (-> p (assoc :id (inc i) :enabled true :exempt_roles #{})
                                                   (update :scope #(or % {}))))
                                     row_policies))}))

(defn demo-user [username]
  (let [u (first (filter #(= username (:username %)) (get-in @demo [:security :users])))]
    {:id 1 :username username :roles (set (:roles u)) :attributes (:attributes u)
     :permissions #{"ask" "sql.view"}}))

(defn acceptance-plans []
  (:plans (read-json "contracts/queryplan/acceptance_plans.valid.json")))
