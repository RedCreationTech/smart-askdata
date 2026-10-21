(ns hongchuang.askdata.datasets
  "数据集与关系页面的状态与事件 (06 §3.3)。所有修改只进工作区草稿, 发布后才对问数生效。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def dim-types [["categorical" "分类"] ["time" "时间"] ["boolean" "布尔"] ["numeric" "数值"] ["geo" "地理"]])
(def cardinalities [["many_to_one" "多对一"] ["one_to_one" "一对一"]])

(defn short-name [ref] (second (str/split (str ref) #"\." 2)))
(defn rel-ref [{:keys [from to]}] (str "rel." (short-name from) "__" (short-name to)))

(defn slug [s]
  (let [x (-> (str/lower-case (str s)) (str/replace #"[^a-z0-9]+" "_") (str/replace #"^_+|_+$" ""))]
    (if (re-find #"^[a-z]" x) x (str "c_" x))))

(defn guess-type
  "字段类型 → 维度类型 (与后端 bootstrap/column-kind 一致, 数值列归为 numeric)。"
  [data-type]
  (let [t (str/lower-case (str data-type))]
    (cond (re-find #"date|time" t) "time"
          (re-find #"^(bool|boolean|tinyint\(1\)|bit\(1\))" t) "boolean"
          (re-find #"char|text|enum|uuid" t) "categorical"
          :else "numeric")))

;; ---------------------------------------------------------------- 加载
(defn- object [db ref kind]
  (some #(when (= ref (:ref %)) %) (get-in db [:datasets :data kind])))

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:datasets :loading?] true)
    :fx [[:http {:url "/semantic/structure" :on-ok [::loaded] :on-err [::failed]}]
         [:http {:url "/semantic/changes" :on-ok [:hongchuang.askdata.model.events/changes-loaded]}]]}))

(rf/reg-event-fx
 ::loaded
 (fn [{:keys [db]} [_ r]]
   (let [open (get-in db [:datasets :open])
         table-id (when open (get-in (some #(when (= open (:ref %)) %) (:datasets r)) [:schema_table :id]))]
     {:db (cond-> (update db :datasets assoc :data r :loading? false :error nil)
            ;; 刚保存过数据集: 表单换成服务端保存后的定义
            (get-in db [:datasets :reset-form?])
            (update :datasets assoc :reset-form? false
                    :form (:definition (some #(when (= open (:ref %)) %) (:datasets r)))))
      :fx [(when (and table-id (not= table-id (get-in db [:datasets :columns :table-id])))
             [:dispatch [::load-columns table-id]])]})))

(rf/reg-event-db ::failed (fn [db [_ e]] (update db :datasets assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::set-q (fn [db [_ q]] (assoc-in db [:datasets :q] q)))
(rf/reg-event-db ::show-deprecated (fn [db [_ on?]] (assoc-in db [:datasets :show-deprecated?] on?)))

;; ---------------------------------------------------------------- 抽屉
(defn- open-fx [db ref new-rel]
  (let [d (some #(when (= ref (:ref %)) %) (get-in db [:datasets :data :datasets]))
        table-id (get-in d [:schema_table :id])]
    {:db (update db :datasets assoc :open ref :form (:definition d) :dim-edits {} :new-dim nil :new-rel new-rel
                 :columns (when table-id {:table-id table-id :loading? true}))
     :fx [(when table-id [:dispatch [::load-columns table-id]])]}))

(rf/reg-event-fx ::open (fn [{:keys [db]} [_ ref]] (open-fx db ref nil)))

(rf/reg-event-db ::close (fn [db _] (update db :datasets assoc :open nil :form nil :dim-edits {} :new-dim nil :new-rel nil)))

(rf/reg-event-fx
 ::load-columns
 (fn [{:keys [db]} [_ tid]]
   {:db (assoc-in db [:datasets :columns] {:table-id tid :loading? true})
    :http {:url (str "/tables/" tid) :on-ok [::columns-loaded tid] :on-err [::columns-loaded tid]}}))

(defn- singular [s] (cond (str/ends-with? s "ies") (str (subs s 0 (- (count s) 3)) "y")
                          (str/ends-with? s "s") (subs s 0 (dec (count s)))
                          :else s))

(defn guess-fk
  "从关系图拖出一条关系时, 猜本表里指向目标数据集的外键字段: 目标主键同名 (非 id) → <单数表名>_id → <表>_id → <ref 名>_id。
  column-names 为 nil (数据源没扫描过, 不知道本表有哪些字段) 时直接取第一个候选。"
  [column-names to-dataset]
  (let [pk (first (get-in to-dataset [:definition :primary_key]))
        table (get-in to-dataset [:definition :source :table])
        short (short-name (:ref to-dataset))
        candidates (distinct (remove nil? [(when (and pk (not= "id" pk)) pk)
                                           (when table (str (singular table) "_id")) (when table (str table "_id"))
                                           (str (singular short) "_id") (str short "_id")]))]
    (if (nil? column-names)
      (first candidates)
      (some (set column-names) candidates))))

(rf/reg-event-db
 ::columns-loaded
 (fn [db [_ tid r]]
   (if (= tid (get-in db [:datasets :columns :table-id]))
     (let [db (assoc-in db [:datasets :columns] {:table-id tid :items (:columns r)})
           {:keys [to from_col]} (get-in db [:datasets :new-rel])]
       (if (and to (str/blank? from_col))
         (if-let [fk (guess-fk (map :column_name (:columns r)) (object db to :datasets))]
           (assoc-in db [:datasets :new-rel :from_col] fk)
           db)
         db))
     db)))

;; ---------------------------------------------------------------- 编辑
(rf/reg-event-db ::edit-form (fn [db [_ k v]] (assoc-in db [:datasets :form k] v)))
(rf/reg-event-db ::edit-dim (fn [db [_ ref k v]] (assoc-in db [:datasets :dim-edits ref k] v)))
(rf/reg-event-db ::reset-dim (fn [db [_ ref]] (update-in db [:datasets :dim-edits] dissoc ref)))

(defn- write [db {:keys [method url body toast]}]
  {:db (assoc-in db [:datasets :saving?] true)
   :http {:method method :url url :body body :on-ok [::written toast] :on-err [::write-failed]}})

(rf/reg-event-fx
 ::written
 (fn [{:keys [db]} [_ toast _r]]
   {:db (-> db (assoc-in [:datasets :saving?] false) (update :model dissoc :meta))
    :toast [:success toast]
    :dispatch [::load]}))

(rf/reg-event-fx
 ::write-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:datasets :saving?] false)
    :toast [:error (err-msg e)]
    :fx [(when (= 409 (:status e)) [:dispatch [::load]])]}))

(rf/reg-event-fx
 ::save-dataset
 (fn [{:keys [db]} _]
   (let [{:keys [open form]} (:datasets db)
         {:keys [revision]} (object db open :datasets)
         clean (cond-> form
                 (str/blank? (:default_time_dimension form)) (dissoc :default_time_dimension))]
     (-> (write db {:method "PUT" :url (str "/semantic/objects/" open) :toast "数据集已保存 (草稿)"
                    :body {:definition clean :revision revision :note "修改数据集"}})
         (update :db assoc-in [:datasets :reset-form?] true)))))

(rf/reg-event-fx
 ::save-dim
 (fn [{:keys [db]} [_ ref]]
   (let [{:keys [definition revision]} (object db ref :dimensions)
         edits (get-in db [:datasets :dim-edits ref])
         d (cond-> (merge definition edits)
             (= "none" (:sensitive edits)) (dissoc :sensitive)
             (not= "categorical" (:type (merge definition edits))) (dissoc :value_index)
             (= "time" (:type (merge definition edits))) (update :time_grains #(or % ["day" "week" "month" "quarter" "year"])))]
     (-> (write db {:method "PUT" :url (str "/semantic/objects/" ref) :toast "维度已保存 (草稿)"
                    :body {:definition d :revision revision :note "修改维度"}})
         (update :db update-in [:datasets :dim-edits] dissoc ref)))))

(rf/reg-event-fx
 ::deprecate
 (fn [{:keys [db]} [_ kind ref]]
   (let [{:keys [revision]} (object db ref kind)]
     (cond-> (write db {:method "POST" :url (str "/semantic/objects/" ref "/deprecate") :toast "已废弃 (发布后生效)"
                        :body {:revision revision}})
       (= kind :datasets) (update :db update :datasets assoc :open nil)))))

;; ---------------------------------------------------------------- 新增维度 / 关系
(rf/reg-event-db
 ::new-dim
 (fn [db [_ v]]
   (assoc-in db [:datasets :new-dim] v)))

(rf/reg-event-db
 ::new-dim-column
 (fn [db [_ col]]
   (let [c (some #(when (= col (:column_name %)) %) (get-in db [:datasets :columns :items]))
         taken (set (map :ref (get-in db [:datasets :data :dimensions])))
         open (get-in db [:datasets :open])
         base (str "dim." (slug col))
         ref (if (taken base) (str "dim." (short-name open) "_" (slug col)) base)]
     (update-in db [:datasets :new-dim] merge
                {:expr col :ref ref :label (or (not-empty (:comment c)) col)
                 :type (if c (guess-type (:data_type c)) "categorical")}))))

(rf/reg-event-db ::edit-new-dim (fn [db [_ k v]] (assoc-in db [:datasets :new-dim k] v)))

(rf/reg-event-fx
 ::add-dim
 (fn [{:keys [db]} _]
   (let [{:keys [ref label expr type]} (get-in db [:datasets :new-dim])
         d (cond-> {:ref (str/trim (str ref)) :label (str/trim (str label)) :dataset (get-in db [:datasets :open])
                    :expr (str/trim (str expr)) :type type}
             (= "time" type) (assoc :time_grains ["day" "week" "month" "quarter" "year"]))]
     (-> (write db {:method "POST" :url "/semantic/objects" :toast (str "已添加维度 " (:label d))
                    :body {:kind "dimension" :definition d}})
         (update :db assoc-in [:datasets :new-dim] nil)))))

(rf/reg-event-db
 ::new-rel
 (fn [db [_ v]] (assoc-in db [:datasets :new-rel] v)))

(rf/reg-event-db
 ::edit-new-rel
 (fn [db [_ k v]]
   (let [db (assoc-in db [:datasets :new-rel k] v)]
     (if (= k :to)
       ;; 选定目标数据集后, 目标字段默认取它的主键
       (let [pk (first (get-in (object db v :datasets) [:definition :primary_key]))]
         (cond-> db pk (assoc-in [:datasets :new-rel :to_col] pk)))
       db))))

(rf/reg-event-fx
 ::add-rel
 (fn [{:keys [db]} _]
   (let [{:keys [to from_col to_col cardinality]} (get-in db [:datasets :new-rel])
         from (get-in db [:datasets :open])
         r {:from from :to to :on [[(str/trim (str from_col)) (str/trim (str to_col))]] :cardinality (or cardinality "many_to_one")}
         ref (rel-ref r)
         old (object db ref :relationships)]
     (-> (if old
           ;; 以前删除 (废弃) 过同一对数据集的关系: 沿用原 ref 恢复并更新定义
           (write db {:method "PUT" :url (str "/semantic/objects/" ref) :toast "已添加关系 (恢复了以前删除的关系)"
                      :body {:definition (assoc r :ref ref) :revision (:revision old) :note "重新添加关系"}})
           (write db {:method "POST" :url "/semantic/objects" :toast "已添加关系"
                      :body {:kind "relationship" :definition (assoc r :ref ref)}}))
         (update :db assoc-in [:datasets :new-rel] nil)))))

;; ---------------------------------------------------------------- 关系图 (06 §3.3)
(def ds-palette ["#1F4FD8" "#D4860B" "#2F9E6E" "#8B5CF6" "#E0457B" "#0B7A80" "#6B7280"])

(defn ds-colors
  "数据源 → 颜色; 有在用数据集的数据源先分配, 颜色在开关 “显示已废弃” 时保持不变。"
  [datasets]
  (let [live? #(not= "deprecated" (:status %))
        codes (fn [xs] (sort (distinct (map #(get-in % [:definition :datasource]) xs))))
        order (distinct (concat (codes (filter live? datasets)) (codes datasets)))]
    (zipmap order (cycle ds-palette))))

(def ^:private level-rank {:error 2 :warning 1})

(defn- worst [issues] (last (sort-by level-rank (map :level issues))))

(defn graph-model
  "关系图数据: 节点 = 数据集, 边 = 关系; 同时做结构检查 (前端即时计算) 并合并发布校验的错误。
  返回 {:nodes :edges :issues :colors}; issue = {:level :error|:warning :kind :dataset|:relationship|:other :ref :message}。"
  [{:keys [datasets dimensions relationships]} {:keys [show-deprecated? validation]}]
  (let [live? #(not= "deprecated" (:status %))
        by-ref (into {} (map (juxt :ref identity)) datasets)
        dim-ds (into {} (map (juxt :ref #(get-in % [:definition :dataset]))) dimensions)
        rel-refs (set (map :ref relationships))
        live-rels (filter live? relationships)
        linked (set (mapcat #(vals (select-keys (:definition %) [:from :to])) live-rels))
        rel-issues
        (for [r live-rels
              :let [{:keys [from to on]} (:definition r)
                    f (by-ref from) t (by-ref to)
                    msg (fn [level m] {:level level :kind :relationship :ref (:ref r) :message m})]
              x (cond
                  (or (nil? f) (nil? t)) [(msg :error (str "引用了不存在的数据集 " (if f to from)))]
                  (not (and (live? f) (live? t)))
                  [(msg :error (str "连着已废弃的数据集 “" (:label (if (live? f) t f)) "”, 发布校验会报错"))]
                  :else
                  (concat
                   (let [a (get-in f [:definition :datasource]) b (get-in t [:definition :datasource])]
                     (when (not= a b) [(msg :error (str "跨数据源 (" a " → " b "): 两张表不在同一个库, 无法在一条 SQL 里关联"))]))
                   (let [pk (get-in t [:definition :primary_key])]
                     (when (and (seq pk) (not= (set pk) (set (map second on))))
                       [(msg :warning (str "关联字段 " (str/join "," (map second on)) " 不是 “" (:label t) "” 的主键 ("
                                           (str/join "," pk) "), 可能重复计数"))]))))]
          x)
        ds-issues (for [d datasets :when (and (live? d) (empty? (get-in d [:definition :primary_key])))]
                    {:level :warning :kind :dataset :ref (:ref d) :message (str "“" (:label d) "” 没有设置主键")})
        val-issues (for [{:keys [ref message]} (:errors validation)]
                     (cond
                       (rel-refs ref) {:level :error :kind :relationship :ref ref :message message}
                       (by-ref ref) {:level :error :kind :dataset :ref ref :message message}
                       (dim-ds ref) {:level :error :kind :dataset :ref (dim-ds ref) :message (str ref ": " message)}
                       :else {:level :error :kind :other :ref ref :message (str ref ": " message)}))
        issues (vec (sort-by (comp - level-rank :level) (distinct (concat val-issues rel-issues ds-issues))))
        by-obj (group-by :ref issues)
        shown-ds (filter #(or show-deprecated? (live? %)) datasets)
        shown (set (map :ref shown-ds))
        colors (ds-colors datasets)
        dim-count (frequencies (map #(get-in % [:definition :dataset]) (filter live? dimensions)))]
    {:colors colors
     :issues issues
     :nodes (vec (for [d shown-ds :let [ds (get-in d [:definition :datasource])]]
                   {:id (:ref d) :label (:label d) :datasource ds :color (colors ds)
                    :dims (dim-count (:ref d) 0) :metrics (:metric_count d 0)
                    :status (:status d) :pending (:pending d) :isolated (not (linked (:ref d)))
                    :level (worst (by-obj (:ref d)))}))
     :edges (vec (for [r relationships
                       :let [{:keys [from to on cardinality]} (:definition r)]
                       :when (and (or show-deprecated? (live? r)) (shown from) (shown to))]
                   {:id (:ref r) :source from :target to :on on :cardinality cardinality
                    :status (:status r) :pending (:pending r) :level (worst (by-obj (:ref r)))}))}))

(rf/reg-event-fx
 ::open-with-rel
 (fn [{:keys [db]} [_ ref]] (open-fx db ref {:cardinality "many_to_one"})))

(rf/reg-event-db ::set-view (fn [db [_ v]] (assoc-in db [:datasets :view] v)))
(rf/reg-event-db ::graph-select (fn [db [_ sel]] (assoc-in db [:datasets :graph :selected] sel)))
(rf/reg-event-db ::connect-mode (fn [db [_ on?]] (assoc-in db [:datasets :graph :connect?] on?)))

(rf/reg-event-fx
 ::connect
 (fn [{:keys [db]} [_ source target]]
   (let [exists? (some #(and (not= "deprecated" (:status %))
                             (= [source target] ((juxt :from :to) (:definition %))))
                       (get-in db [:datasets :data :relationships]))
         t (object db target :datasets)]
     (cond
       (or (nil? target) (= source target)) {}
       exists? {:toast [:warning "这两个数据集之间已经有这条关系了"]}
       :else (-> (open-fx db source {:to target :to_col (first (get-in t [:definition :primary_key])) :cardinality "many_to_one"
                                     ;; 扫描过的表等字段加载后再猜 (见 ::columns-loaded); 没扫描过的按命名直接猜
                                     :from_col (when-not (get-in (object db source :datasets) [:schema_table :id]) (guess-fk nil t))})
                 (update :db assoc-in [:datasets :graph :connect?] false))))))

(rf/reg-event-fx
 ::validate
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:datasets :validation] {:loading? true})
    :http {:method "POST" :url "/semantic/validate" :on-ok [::validated] :on-err [::validate-failed]}}))

(rf/reg-event-db ::validated (fn [db [_ r]] (assoc-in db [:datasets :validation] {:result r})))
(rf/reg-event-db ::validate-failed (fn [db [_ e]] (assoc-in db [:datasets :validation] {:error (err-msg e)})))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:datasets db)))

(rf/reg-sub
 ::rows
 :<- [::state]
 (fn [{:keys [data q show-deprecated?]} _]
   (let [q (str/lower-case (str/trim (or q "")))
         dims (group-by #(get-in % [:definition :dataset]) (remove #(= "deprecated" (:status %)) (:dimensions data)))
         rels (remove #(= "deprecated" (:status %)) (:relationships data))
         all (:datasets data)]
     {:total (count (remove #(= "deprecated" (:status %)) all))
      :deprecated (count (filter #(= "deprecated" (:status %)) all))
      :items (for [d all
                   :when (or show-deprecated? (not= "deprecated" (:status d)))
                   :let [src (get-in d [:definition :source])]
                   :when (or (str/blank? q)
                             (some #(str/includes? (str/lower-case (str %)) q)
                                   [(:label d) (:ref d) (:table src) (get-in d [:definition :datasource])]))]
               (assoc d :dim_count (count (dims (:ref d)))
                      :rel_count (count (filter #(or (= (:ref d) (get-in % [:definition :from]))
                                                     (= (:ref d) (get-in % [:definition :to]))) rels))))})))

(rf/reg-sub
 ::open-detail
 :<- [::state]
 (fn [{:keys [data open form dim-edits columns new-dim new-rel saving? show-deprecated?]} _]
   (when-let [d (some #(when (= open (:ref %)) %) (:datasets data))]
     ;; 已废弃的维度/关系默认不显示 (与列表的“显示已废弃”开关一致); 待发布的废弃仍显示, 便于确认
     (let [shown? #(or show-deprecated? (not= "deprecated" (:status %)) (:pending %))]
     {:dataset d
      :form form
      :dirty? (not= form (:definition d))
      :dimensions (for [x (:dimensions data) :when (and (= open (get-in x [:definition :dataset])) (shown? x))]
                    (assoc x :edits (get dim-edits (:ref x))))
      :relationships (filter #(and (shown? %) (or (= open (get-in % [:definition :from])) (= open (get-in % [:definition :to]))))
                             (:relationships data))
      :datasets (:datasets data)
      :all-dimensions (:dimensions data)
      :columns columns
      :new-dim new-dim
      :new-rel new-rel
      :saving? saving?}))))

(rf/reg-sub
 ::graph
 :<- [::state]
 (fn [{:keys [data show-deprecated? validation graph]} _]
   (assoc (graph-model data {:show-deprecated? show-deprecated? :validation (:result validation)})
          :selected (:selected graph) :connect? (:connect? graph) :validation validation)))
