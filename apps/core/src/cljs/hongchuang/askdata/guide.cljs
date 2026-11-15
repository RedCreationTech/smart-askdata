(ns hongchuang.askdata.guide
  "跨源向导的状态与事件 (智治引擎 M4, 指标4 的 4-A4)。

  用户在界面上选数据源 → 选实体(表) → 配关联键 → 勾字段与聚合 → 生成跨源 SQL,
  全程不手写 SQL。生成的语句仍走联邦视图的白名单校验与执行路径。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e]
  (or (get-in e [:error :message]) "请求失败"))

(def blank
  {:catalog nil :loading? false :error nil
   :mode "join"
   :sources []
   :entities []
   :joins []
   :filters []
   :aggregates? false
   :sql nil :params {} :validation nil :result nil :busy false
   :save {:code "" :name "" :description ""}})

(defn- entity-columns
  "实体上被勾选的字段 (默认全选), 附带聚合方式。"
  [e]
  (mapv (fn [n]
          {:name n :agg (get-in e [:aggs n])})
        (or (:selected e) (map :name (:columns e)))))

(defn- entity-payload [e]
  {:source (:source e) :schema (:schema e) :table (:table e) :columns (entity-columns e)})

(defn- payload [state]
  {:mode (:mode state)
   :entities (mapv entity-payload (:entities state))
   :joins (mapv (fn [j] {:type (:type j)
                          :left {:entity (:left_entity j) :column (:left_column j)}
                          :right {:entity (:right_entity j) :column (:right_column j)}})
                (:joins state))
   :filters (mapv (fn [f] {:entity (:entity f) :column (:column f) :op (:op f) :value (:value f)})
                  (:filters state))
   :aggregates (:aggregates? state)})

(defn- sources-of [state]
  (vec (distinct (map :source (:entities state)))))

(defn- invalidate
  "配置一变, 旧的 SQL / 校验 / 结果都作废。"
  [s]
  (merge s {:sql nil :validation nil :result nil}))

;; ---------------------------------------------------------------- 目录
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (update db :guide #(merge blank % {:loading? true :error nil}))
    :http {:url "/federation/catalog" :on-ok [::loaded] :on-err [::failed]}}))

(rf/reg-event-db
 ::loaded
 (fn [db [_ r]]
   (update db :guide merge {:catalog (:sources r) :loading? false :error nil})))

(rf/reg-event-db
 ::failed
 (fn [db [_ e]]
   (update db :guide merge {:loading? false :error (err-msg e)})))

;; ---------------------------------------------------------------- 配置
(defn- entity-idx
  "按 数据源+表名 在实体列表里定位下标。"
  [entities source table]
  (first (keep-indexed (fn [i e] (when (and (= source (:source e)) (= table (:table e))) i)) entities)))

(defn- shift-idx [i removed]
  (if (> i removed) (dec i) i))

(defn- remove-at
  "按下标删除一项。"
  [coll idx]
  (vec (reduce (fn [acc [i x]] (if (= i idx) acc (conj acc x))) [] (map-indexed vector coll))))

(defn- keep-valid
  "保留 f 返回非 nil 的项。"
  [f coll]
  (vec (reduce (fn [acc x] (let [y (f x)] (if (nil? y) acc (conj acc y)))) [] coll)))

(defn- add-entity
  "把一张表作为实体加入配置 (同一张表不重复加入)。"
  [g {:keys [source schema table id columns table_type]}]
  (if (some #(and (= source (:source %)) (= table (:table %))) (:entities g))
    g
    (update g :entities
            (fn [es]
              (conj (vec (or es []))
                    {:source source :schema schema :table table :id id :table_type table_type
                     :columns (mapv (fn [c] {:name (:name c) :type (:type c) :pk (:pk c)}) columns)
                     :selected (mapv :name columns)
                     :aggs {}})))))

(defn- drop-entity
  "删掉第 idx 个实体, 并同步修正关联/过滤里引用的实体序号。"
  [g idx]
  (-> g
      invalidate
      (update :entities #(remove-at % idx))
      (update :joins
              (fn [js]
                (keep-valid (fn [j]
                              (let [l (:left_entity j) r (:right_entity j)]
                                (when (and (not= l idx) (not= r idx))
                                  (assoc j :left_entity (shift-idx l idx)
                                         :right_entity (shift-idx r idx)))))
                            js)))
      (update :filters
              (fn [fs]
                (keep-valid (fn [f]
                              (when (not= idx (:entity f))
                                (assoc f :entity (shift-idx (:entity f) idx))))
                            fs)))))

(rf/reg-event-db
 ::reset
 (fn [db _]
   (assoc db :guide (assoc blank :catalog (get-in db [:guide :catalog])))))

(rf/reg-event-db
 ::set-mode
 (fn [db [_ m]]
   (update db :guide #(invalidate (assoc % :mode m)))))

(rf/reg-event-db
 ::set-sources
 (fn [db [_ codes]]
   (update db :guide
           (fn [g]
             (let [keep (set codes)
                   g (reduce (fn [g e]
                               (if (contains? keep (:source e))
                                 g
                                 (if-let [idx (entity-idx (:entities g) (:source e) (:table e))]
                                   (drop-entity g idx)
                                   g)))
                             g
                             (:entities g))]
               (invalidate (assoc g :sources (vec codes))))))))

(rf/reg-event-db
 ::set-source-tables
 (fn [db [_ {:keys [source tables meta]}]]
   (update db :guide
           (fn [g]
             (let [chosen (set tables)
                   g (reduce (fn [g e]
                               (if (and (= source (:source e)) (not (contains? chosen (:table e))))
                                 (if-let [idx (entity-idx (:entities g) source (:table e))]
                                   (drop-entity g idx)
                                   g)
                                 g))
                             g
                             (:entities g))
                   g (reduce (fn [g t] (add-entity g (assoc t :source source)))
                             g
                             meta)]
               (invalidate g))))))

(rf/reg-event-db
 ::remove-entity
 (fn [db [_ idx]]
   (update db :guide #(drop-entity % idx))))

(rf/reg-event-db
 ::set-columns
 (fn [db [_ idx names]]
   (update-in db [:guide :entities]
              (fn [es] (mapv (fn [i e] (if (= i idx) (update e :selected (fnil vec []) (vec names)) e)) (range) es)))))

(rf/reg-event-db
 ::set-agg
 (fn [db [_ idx column agg]]
   (update-in db [:guide :entities]
              (fn [es]
                (mapv (fn [i e]
                        (if (= i idx)
                          (update e :aggs (fn [m] (cond-> (or m {}) (nil? agg) (dissoc column) (agg) (assoc column agg))))
                          e))
                      (range) es)))))

;; ---------------------------------------------------------------- 关联
(rf/reg-event-db
 ::add-join
 (fn [db _]
   (update-in db [:guide :joins] (fnil conj []) {:type "inner" :left_entity 0 :left_column nil :right_entity 0 :right_column nil})))

(rf/reg-event-db
 ::remove-join
 (fn [db [_ idx]]
   (update-in db [:guide :joins] (fn [js] (remove-at js idx)))))

(rf/reg-event-db
 ::set-join
 (fn [db [_ idx k v]]
   (update-in db [:guide :joins]
              (fn [js] (mapv (fn [i j] (if (= i idx) (assoc j k v) j)) (range) js)))))

(rf/reg-event-db
 ::add-filter
 (fn [db _]
   (update-in db [:guide :filters] (fnil conj []) {:entity 0 :column nil :op "=" :value ""})))

(rf/reg-event-db
 ::remove-filter
 (fn [db [_ idx]]
   (update-in db [:guide :filters] (fn [fs] (remove-at fs idx)))))

(rf/reg-event-db
 ::set-filter
 (fn [db [_ idx k v]]
   (update-in db [:guide :filters]
              (fn [fs] (mapv (fn [i f] (if (= i idx) (assoc f k v) f)) (range) fs)))))

(rf/reg-event-db
 ::toggle-aggregates
 (fn [db _]
   (update db :guide #(invalidate (update % :aggregates? not)))))

;; ---------------------------------------------------------------- 生成 / 试算 / 保存
(rf/reg-event-fx
 ::generate
 (fn [{:keys [db]} _]
   (let [g (:guide db)]
     (if (empty? (:entities g))
       {:toast [:warning "先选至少一张表"]}
       {:db (assoc-in db [:guide :busy] true)
        :http {:method "POST" :url "/federation/generate" :body (payload g)
               :on-ok [::generated] :on-err [::gen-failed]}}))))

(rf/reg-event-fx
 ::generated
 (fn [{:keys [db]} [_ r]]
   {:db (update db :guide merge {:busy false :sql (:sql r) :params (:params r) :validation nil :result nil :error nil})
    :toast [:success (str "已生成跨源 SQL · " (count (:sources r)) " 个数据源")]}))

(rf/reg-event-fx
 ::gen-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update db :guide merge {:busy false :error (err-msg e)})}))

(rf/reg-event-fx
 ::preview
 (fn [{:keys [db]} _]
   (let [g (:guide db)]
     (if (str/blank? (str (:sql g)))
       {:toast [:warning "先生成跨源 SQL"]}
       {:db (assoc-in db [:guide :busy] true)
        :http {:method "POST" :url "/federation/preview"
               :body {:sql (:sql g) :sources (sources-of g) :params (:params g) :limit 200 :timeout_ms 60000}
               :on-ok [::previewed] :on-err [::preview-failed]}}))))

(rf/reg-event-fx
 ::previewed
 (fn [{:keys [db]} [_ r]]
   {:db (update db :guide merge {:busy false :result r :error nil})
    :toast [:success (str "试算完成 · " (:row_count r) " 行")]}))

(rf/reg-event-fx
 ::preview-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update db :guide merge {:busy false :error (err-msg e)})}))

(rf/reg-event-db
 ::set-save-field
 (fn [db [_ k v]]
   (update-in db [:guide :save] assoc k v)))

(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} _]
   (let [g (:guide db)
         {:keys [code name description]} (:save g)]
     (cond
       (str/blank? (str (:sql g))) {:toast [:warning "先生成跨源 SQL"]}
       (str/blank? (str name)) {:toast [:warning "给视图起个名字"]}
       :else
       {:db (assoc-in db [:guide :busy] true)
        :http {:method "POST" :url "/federation/views"
               :body {:code code :name name :description description :sql (:sql g)
                      :sources (sources-of g) :max_rows 1000 :timeout_ms 60000 :status "active"}
               :on-ok [::saved] :on-err [::save-failed]}}))))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} [_ v]]
   {:db (-> db
            (assoc-in [:guide :busy] false)
            (assoc-in [:guide :save] {:code "" :name "" :description ""})
            (update :guide dissoc :result))
    :fx [[:toast [:success (str "已保存视图 " (:name v))]]
         [:dispatch [:hongchuang.askdata.events/navigate :federation {}]]]}))

(rf/reg-event-fx
 ::save-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update db :guide merge {:busy false :error (err-msg e)})}))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:guide db)))
(rf/reg-sub ::catalog (fn [db _] (get-in db [:guide :catalog])))
(rf/reg-sub ::sql (fn [db _] (get-in db [:guide :sql])))
