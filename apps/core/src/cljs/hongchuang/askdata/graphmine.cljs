(ns hongchuang.askdata.graphmine
  "图关系挖掘页面状态 (智治引擎 M5): 数据源、实体检索、邻居、最短路径、社区发现、只读 Cypher。"
  (:require
   [re-frame.core :as rf]))

(defn- err-msg [e]
  (or (get-in e [:error :message]) "请求失败"))

(def initial
  {:datasources nil :sources-loading? false
   :source nil :overview nil
   :mode "search"
   :label "" :keyword "" :results nil
   :selected nil :graph nil
   :from nil :to nil :max-depth 10 :path nil
   :community-label "" :community-limit 400 :min-size 3 :communities nil
   :cypher "MATCH (n:Equipment) RETURN n.name AS 名称, n.model AS 型号, n.category AS 类别 ORDER BY n.code LIMIT 25"
   :cypher-result nil
   :assignment nil
   :graph-params nil :writeback nil
   :busy nil :error nil})

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (-> db
            (update :graphmine #(merge initial %))
            (assoc-in [:graphmine :sources-loading?] true))
    :http {:url "/graphmine/datasources" :on-ok [::sources-loaded] :on-err [::sources-failed]}}))

(rf/reg-event-fx
 ::sources-loaded
 (fn [{:keys [db]} [_ r]]
   (let [items (:items r)
         db (-> db
                (assoc-in [:graphmine :datasources] items)
                (assoc-in [:graphmine :sources-loading?] false)
                (assoc-in [:graphmine :error] (when (empty? items) "当前账号没有可用的 Neo4j 数据源授权")))]
     (if (and (empty? items) (nil? (get-in db [:graphmine :source])))
       {:db db}
       {:db db
        :dispatch [::select-source (or (get-in db [:graphmine :source]) (:code (first items)))]}))))

(rf/reg-event-db
 ::sources-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:graphmine :sources-loading?] false)
       (assoc-in [:graphmine :error] (err-msg e)))))

(rf/reg-event-fx
 ::select-source
 (fn [{:keys [db]} [_ code]]
   (let [db (-> db
                (assoc-in [:graphmine :source] code)
                (update :graphmine merge {:overview nil :results nil :selected nil :graph nil
                                          :path nil :from nil :to nil :communities nil
                                          :graph-params nil :writeback nil
                                          :assignment nil :cypher-result nil :error nil}))]
     {:db db
      :http {:method "POST" :url "/graphmine/overview" :body {:datasource code}
             :on-ok [::overview-loaded] :on-err [::overview-failed]}})))

(rf/reg-event-db
 ::overview-loaded
 (fn [db [_ r]]
   (assoc-in db [:graphmine :overview] (:overview r))))

(rf/reg-event-db
 ::overview-failed
 (fn [db [_ e]] (assoc-in db [:graphmine :error] (err-msg e))))

(rf/reg-event-db
 ::set
 (fn [db [_ k v]]
   (update db :graphmine assoc k v)))

(rf/reg-event-fx
 ::set-mode
 (fn [{:keys [db]} [_ mode]]
   {:db (update db :graphmine assoc :mode mode :error nil)}))

;; ---------------------------------------------------------------- 检索
(rf/reg-event-fx
 ::search
 (fn [{:keys [db]} _]
   (let [{:keys [source label keyword]} (:graphmine db)]
     (if (nil? source)
       {:db (assoc-in db [:graphmine :error] "请先选择 Neo4j 数据源") :toast [:error "请先选择 Neo4j 数据源"]}
       {:db (-> db (assoc-in [:graphmine :busy] :search) (assoc-in [:graphmine :error] nil))
        :http {:method "POST" :url "/graphmine/search"
               :body {:datasource source :label (or label "") :keyword (or keyword "") :limit 30}
               :on-ok [::search-loaded] :on-err [::failed :search]}}))))

(rf/reg-event-db
 ::search-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:graphmine :results] (:items r))
       (assoc-in [:graphmine :busy] nil)
       (assoc-in [:graphmine :error] nil))))

;; ---------------------------------------------------------------- 邻居 / 路径
(rf/reg-event-fx
 ::expand
 (fn [{:keys [db]} [_ node depth]]
   (let [{:keys [source]} (:graphmine db)
         params {:mode "neighbors" :node_id (:id node) :depth (or depth 1) :limit 600}]
     {:db (-> db
              (assoc-in [:graphmine :busy] :graph)
              (assoc-in [:graphmine :graph-params] params)
              (assoc-in [:graphmine :error] nil))
      :http {:method "POST" :url "/graphmine/neighbors"
             :body (assoc params :datasource source)
             :on-ok [::graph-loaded] :on-err [::failed :graph]}})))

(rf/reg-event-db
 ::graph-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:graphmine :graph] r)
       (assoc-in [:graphmine :selected] (:root r))
       (assoc-in [:graphmine :assignment] nil)
       (assoc-in [:graphmine :writeback] nil)
       (assoc-in [:graphmine :busy] nil))))

(rf/reg-event-db
 ::select-node
 (fn [db [_ node]]
   (assoc-in db [:graphmine :selected] node)))

(rf/reg-event-db
 ::set-endpoint
 (fn [db [_ side node]]
   (update-in db [:graphmine side] (constantly node))))

(rf/reg-event-fx
 ::shortest-path
 (fn [{:keys [db]} _]
   (let [{:keys [source from to max-depth]} (:graphmine db)]
     (cond
       (nil? source) {:db (assoc-in db [:graphmine :error] "请先选择 Neo4j 数据源") :toast [:error "请先选择 Neo4j 数据源"]}
       (or (nil? from) (nil? to)) {:db (assoc-in db [:graphmine :error] "请分别选择起点和终点") :toast [:error "请分别选择起点和终点"]}
       :else (let [params {:mode "shortest_path" :from_id (:id from) :to_id (:id to) :max_depth max-depth}]
               {:db (-> db
                        (assoc-in [:graphmine :busy] :path)
                        (assoc-in [:graphmine :graph-params] params)
                        (assoc-in [:graphmine :error] nil))
                :http {:method "POST" :url "/graphmine/shortest-path"
                       :body (assoc params :datasource source)
                       :on-ok [::path-loaded] :on-err [::failed :path]}})))))

(rf/reg-event-db
 ::path-loaded
 (fn [db [_ r]]
   (let [db (-> db
                (assoc-in [:graphmine :path] r)
                (assoc-in [:graphmine :writeback] nil)
                (assoc-in [:graphmine :busy] nil))]
     (if (:found r)
       (-> db
           (assoc-in [:graphmine :graph] {:nodes (:nodes r) :edges (:edges r)})
           (assoc-in [:graphmine :assignment] nil)
           (assoc-in [:graphmine :selected] nil))
       db))))

;; ---------------------------------------------------------------- 社区发现
(rf/reg-event-fx
 ::communities
 (fn [{:keys [db]} _]
   (let [{:keys [source community-label community-limit min-size]} (:graphmine db)]
     (if (nil? source)
       {:db (assoc-in db [:graphmine :error] "请先选择 Neo4j 数据源") :toast [:error "请先选择 Neo4j 数据源"]}
       (let [params {:mode "communities" :label (or community-label "")
                     :limit community-limit :min_size min-size}]
         {:db (-> db
                  (assoc-in [:graphmine :busy] :communities)
                  (assoc-in [:graphmine :graph-params] params)
                  (assoc-in [:graphmine :error] nil))
          :http {:method "POST" :url "/graphmine/communities"
                 :body (assoc params :datasource source)
                 :on-ok [::communities-loaded] :on-err [::failed :communities]}})))))

(rf/reg-event-db
 ::communities-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:graphmine :communities] r)
       (assoc-in [:graphmine :assignment]
                 (into {} (map (fn [[k v]] [(if (keyword? k) (name k) (str k)) v])) (:assignment r)))
       (assoc-in [:graphmine :graph] {:nodes (:nodes r) :edges (:edges r)})
       (assoc-in [:graphmine :selected] nil)
       (assoc-in [:graphmine :writeback] nil)
       (assoc-in [:graphmine :busy] nil))))

;; ---------------------------------------------------------------- Cypher
(rf/reg-event-fx
 ::run-cypher
 (fn [{:keys [db]} _]
   (let [{:keys [source cypher]} (:graphmine db)]
     (if (nil? source)
       {:db (assoc-in db [:graphmine :error] "请先选择 Neo4j 数据源") :toast [:error "请先选择 Neo4j 数据源"]}
       {:db (-> db (assoc-in [:graphmine :busy] :cypher) (assoc-in [:graphmine :error] nil))
        :http {:method "POST" :url "/graphmine/cypher"
               :body {:datasource source :cypher cypher :params {} :limit 200}
               :on-ok [::cypher-loaded] :on-err [::failed :cypher]}}))))

(rf/reg-event-db
 ::cypher-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:graphmine :cypher-result] r)
       (assoc-in [:graphmine :busy] nil))))

;; ---------------------------------------------------------------- 回写动态本体 (指标5 加分项 5-C1)
(rf/reg-event-fx
 ::writeback-ontology
 (fn [{:keys [db]} _]
   (let [{:keys [source graph-params]} (:graphmine db)]
     (cond
       (nil? source) {:db (assoc-in db [:graphmine :error] "请先选择 Neo4j 数据源") :toast [:error "请先选择 Neo4j 数据源"]}
       (nil? graph-params) {:db (assoc-in db [:graphmine :error] "请先执行邻居展开、最短路径或社区发现") :toast [:error "请先执行邻居展开、最短路径或社区发现"]}
       :else {:db (-> db (assoc-in [:graphmine :busy] :writeback) (assoc-in [:graphmine :error] nil))
              :http {:method "POST" :url "/graphmine/ontology-draft"
                     :body (assoc graph-params :datasource source)
                     :on-ok [::writeback-loaded] :on-err [::failed :writeback]}}))))

(rf/reg-event-fx
 ::writeback-loaded
 (fn [{:keys [db]} [_ r]]
   {:db (-> db
            (assoc-in [:graphmine :writeback] r)
            (assoc-in [:graphmine :busy] nil))
    :toast [(if (pos? (:count r 0)) :success :info)
            (str "已登记 " (:count r 0) " 个本体草稿")]}))

;; ---------------------------------------------------------------- 失败
(rf/reg-event-db
 ::failed
 (fn [db [_ _busy e]]
   (-> db
       (assoc-in [:graphmine :busy] nil)
       (assoc-in [:graphmine :error] (err-msg e)))))

;; ---------------------------------------------------------------- 订阅
(rf/reg-sub ::state (fn [db _] (or (:graphmine db) initial)))
(rf/reg-sub ::source :<- [::state] (fn [s _] (:source s)))
(rf/reg-sub ::graph :<- [::state] (fn [s _] (:graph s)))
(rf/reg-sub ::overview :<- [::state] (fn [s _] (:overview s)))
(rf/reg-sub ::selected :<- [::state] (fn [s _] (:selected s)))
(rf/reg-sub ::mode :<- [::state] (fn [s _] (:mode s)))
