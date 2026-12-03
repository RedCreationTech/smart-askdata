(ns hongchuang.askdata.pipelines
  "拖拽编排与数据 API 页面状态 (智治引擎 M6, 指标6)。

  画布上的节点与连线保存为 DAG, 由 Core 编译成跨源 SQL; 发布后冻结为对外只读 API。
  坐标/缩放等纯视觉状态放在视图层, 这里只存可持久化的图与页面状态。"
  (:require
   [re-frame.core :as rf]))

(def node-types ["source" "filter" "quality" "select" "derive" "deduplicate"
                 "join" "aggregate" "sort" "output"])

(def node-labels
  {"source" "数据源" "filter" "筛选" "quality" "质量规则" "select" "选择列"
   "derive" "字段转换" "deduplicate" "去重" "join" "关联"
   "aggregate" "聚合" "sort" "排序" "output" "输出"})

(def node-colors
  {"source" "#1F4FD8" "filter" "#D46B08" "quality" "#E5484D" "select" "#08979C"
   "derive" "#13A8A8" "deduplicate" "#FA8C16" "join" "#722ED1"
   "aggregate" "#C41D7F" "sort" "#D48806" "output" "#237804"})

(def max-inputs {"source" 0 "join" 2 "output" 1 "filter" 1 "quality" 1 "select" 1
   "derive" 1 "deduplicate" 1 "aggregate" 1 "sort" 1})

(def initial
  {:tab "studio"
   :list nil :list-loading? false
   :current nil
   :draft nil
   :selected nil
   :connecting nil
   :datasources nil
   :tables {}
   :preview nil :preview-open? false :preview-loading? false :preview-params {}
   :publish-open? false :publish-form nil :published nil
   :schedule-open? false :schedule nil :schedule-form {:interval_minutes 60 :enabled true :params-text "{}"}
   :apis nil :apis-loading? false :api-token nil
   :busy nil :error nil})

(defn- uid [prefix] (str prefix (subs (str (random-uuid)) 0 6)))

(defn- err-msg [e] (or (get-in e [:error :message]) "请求失败"))

(defn empty-graph [] {:nodes [] :edges []})

(defn default-config [t]
  (case t
    "source" {:datasource "" :schema_name "public" :table ""}
    "filter" {:condition "status = 'completed'"}
    "quality" {:condition "id IS NOT NULL"}
    "select" {:columns "col_a AS 别名_a\ncol_b AS 别名_b"}
    "derive" {:expressions "price * quantity AS amount"}
    "deduplicate" {:keys "id" :order_by "updated_at DESC"}
    "join" {:how "inner" :left_key "id" :right_key "id" :columns "lft.*, rgt.*"}
    "aggregate" {:group_by "" :metrics "count(*) AS 行数"}
    "sort" {:by "" :limit 200}
    "output" {:params []}
    {}))

(defn- add-node
  ([graph type] (add-node graph type nil))
  ([graph type pos]
   (let [n (count (:nodes graph))
         pos (or pos {:x (+ 60 (* 28 (mod n 6))) :y (+ 60 (* 28 (mod n 6)))})
         node {:id (uid (subs type 0 1)) :type type
               :x (double (:x pos)) :y (double (:y pos))
               :config (default-config type)}]
     (update graph :nodes conj node))))

(defn sample-graph
  "示例: ERP 数据质量校验、转换、去重后，按产品品类汇总销售额 (15 节点)。"
  []
  {:nodes
   [{:id "s1" :type "source" :x 30 :y 40
     :config {:datasource "erp" :schema_name "public" :table "sales_order_line"}}
    {:id "q1" :type "quality" :x 210 :y 40
     :config {:condition "line_id IS NOT NULL AND amount_excl_tax >= 0"}}
    {:id "d1" :type "derive" :x 390 :y 40
     :config {:expressions "amount_excl_tax * 1.0 AS normalized_amount"}}
    {:id "u1" :type "deduplicate" :x 570 :y 40
     :config {:keys "line_id" :order_by "line_id DESC"}}
    {:id "f1" :type "filter" :x 750 :y 40
     :config {:condition "normalized_amount >= :min_amount"}}
    {:id "s2" :type "source" :x 210 :y 170
     :config {:datasource "erp" :schema_name "public" :table "sales_order"}}
    {:id "f2" :type "filter" :x 390 :y 170
     :config {:condition "status = 'completed'"}}
    {:id "s4" :type "source" :x 30 :y 320
     :config {:datasource "erp" :schema_name "public" :table "product"}}
    {:id "j1" :type "join" :x 570 :y 80
     :config {:how "inner" :left_key "order_id" :right_key "order_id"
              :columns "lft.order_id AS order_id, lft.product_id AS product_id,\nlft.normalized_amount AS amount, rgt.order_date AS order_date"}}
    {:id "j2" :type "join" :x 750 :y 140
     :config {:how "inner" :left_key "product_id" :right_key "product_id"
              :columns "lft.*, rgt.category_id AS category_id"}}
    {:id "s3" :type "source" :x 570 :y 340
     :config {:datasource "erp" :schema_name "public" :table "product_category"}}
    {:id "j3" :type "join" :x 930 :y 190
     :config {:how "inner" :left_key "category_id" :right_key "category_id"
              :columns "lft.*, rgt.category_name AS category_name"}}
    {:id "a1" :type "aggregate" :x 1110 :y 190
     :config {:group_by "category_name"
              :metrics "sum(amount) AS 销售额\ncount(*) AS 订单行数"}}
    {:id "so1" :type "sort" :x 1110 :y 350
     :config {:by "销售额 DESC" :limit 100}}
    {:id "o1" :type "output" :x 1110 :y 500
     :config {:params [{:name "min_amount" :type "number" :default 0
                        :description "最小行金额 (不含税)"}]}}]
   :edges
   [{:id "e1" :source "s1" :target "q1"}
    {:id "e1a" :source "q1" :target "d1"}
    {:id "e1b" :source "d1" :target "u1"}
    {:id "e1c" :source "u1" :target "f1"}
    {:id "e2" :source "f1" :target "j1" :target_handle "left"}
    {:id "e3" :source "s2" :target "f2"}
    {:id "e4" :source "f2" :target "j1" :target_handle "right"}
    {:id "e5" :source "s4" :target "j2" :target_handle "right"}
    {:id "e6" :source "j1" :target "j2" :target_handle "left"}
    {:id "e7" :source "s3" :target "j3" :target_handle "right"}
    {:id "e8" :source "j2" :target "j3" :target_handle "left"}
    {:id "e9" :source "j3" :target "a1"}
    {:id "e10" :source "a1" :target "so1"}
    {:id "e11" :source "so1" :target "o1"}]})

;; ---------------------------------------------------------------- 订阅
(rf/reg-sub ::state (fn [db _] (:pipelines db)))

;; ---------------------------------------------------------------- 列表 / 打开
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (-> db
            (update :pipelines #(merge initial %))
            (assoc-in [:pipelines :list-loading?] true)
            (assoc-in [:pipelines :error] nil))
    :fx [[:http {:url "/pipelines" :on-ok [::list-loaded] :on-err [::list-failed]}]
         [:http {:url "/datasources" :on-ok [::datasources-loaded]}]
         [:dispatch [::load-apis]]]}))

(rf/reg-event-fx
 ::load-list
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:pipelines :list-loading?] true)
    :http {:url "/pipelines" :on-ok [::list-loaded] :on-err [::list-failed]}}))

(rf/reg-event-db
 ::list-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:pipelines :list] (:items r))
       (assoc-in [:pipelines :list-loading?] false))))

(rf/reg-event-db
 ::list-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :list-loading?] false)
       (assoc-in [:pipelines :error] (err-msg e)))))

(rf/reg-event-db
 ::datasources-loaded
 (fn [db [_ r]]
   (assoc-in db [:pipelines :datasources] (:items r))))

(rf/reg-event-fx
 ::new
 (fn [{:keys [db]} _]
   {:db (-> db
            (assoc-in [:pipelines :tab] "studio")
            (assoc-in [:pipelines :current] nil)
            (assoc-in [:pipelines :draft] {:id nil :code "" :name "" :description ""
                                          :status "draft" :graph (empty-graph)})
            (assoc-in [:pipelines :selected] nil)
            (assoc-in [:pipelines :connecting] nil)
            (assoc-in [:pipelines :published] nil)
            (assoc-in [:pipelines :error] nil))}))

(rf/reg-event-fx
 ::sample
 (fn [{:keys [db]} _]
   {:db (-> db
            (assoc-in [:pipelines :tab] "studio")
            (assoc-in [:pipelines :current] nil)
            (assoc-in [:pipelines :draft] {:id nil
                                          :code (str "erp_sales_demo_" (subs (str (js/Date.now)) 7))
                                          :name "ERP 品类销售额 (示例)"
                                          :description "按产品品类统计已完成订单的销售额"
                                          :status "draft"
                                          :graph (sample-graph)})
            (assoc-in [:pipelines :selected] nil)
            (assoc-in [:pipelines :connecting] nil)
            (assoc-in [:pipelines :error] nil))
    :fx [[:dispatch [::load-tables "erp"]]]}))

(rf/reg-event-fx
 ::open
 (fn [{:keys [db]} [_ id]]
   {:db (-> db
            (assoc-in [:pipelines :tab] "studio")
            (assoc-in [:pipelines :selected] nil)
            (assoc-in [:pipelines :connecting] nil)
            (assoc-in [:pipelines :published] nil)
            (assoc-in [:pipelines :error] nil)
            (assoc-in [:pipelines :busy] :open))
    :http {:url (str "/pipelines/" id)
           :on-ok [::opened]
           :on-err [::open-failed]}}))

(rf/reg-event-fx
 ::opened
 (fn [{:keys [db]} [_ p]]
   {:db (-> db
            (assoc-in [:pipelines :busy] nil)
            (assoc-in [:pipelines :current] p)
            (assoc-in [:pipelines :draft] {:id (:id p) :code (:code p) :name (:name p)
                                          :description (:description p)
                                          :status (:status p) :graph (:graph p)}))
    :fx (into (mapv (fn [code] [:dispatch [::load-tables code]]) (or (:sources p) []))
              [[:http {:url (str "/pipelines/" (:id p) "/schedule")
                       :on-ok [::schedule-loaded]}]])}))

(rf/reg-event-db
 ::open-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :busy] nil)
       (assoc-in [:pipelines :error] (err-msg e)))))

(rf/reg-event-db
 ::set-tab
 (fn [db [_ tab]]
   (assoc-in db [:pipelines :tab] tab)))

(rf/reg-event-db
 ::set-draft
 (fn [db [_ k v]]
   (assoc-in db [:pipelines :draft k] v)))

;; ---------------------------------------------------------------- 调度
(rf/reg-event-fx
 ::open-schedule
 (fn [{:keys [db]} _]
   (let [id (get-in db [:pipelines :draft :id])]
     (if id
       {:db (assoc-in db [:pipelines :schedule-open?] true)
        :http {:url (str "/pipelines/" id "/schedule") :on-ok [::schedule-loaded] :on-err [::schedule-failed]}}
       {:toast [:warning "请先保存编排"]}))))

(rf/reg-event-db
 ::schedule-loaded
 (fn [db [_ r]]
   (let [s (:schedule r)]
     (-> db
         (assoc-in [:pipelines :schedule] s)
         (assoc-in [:pipelines :schedule-form]
                   {:interval_minutes (or (:interval_minutes s) 60)
                    :enabled (if (nil? s) true (:enabled s))
                    :params-text (js/JSON.stringify (clj->js (or (:params s) {})) nil 2)})))))

(rf/reg-event-db ::close-schedule (fn [db _] (assoc-in db [:pipelines :schedule-open?] false)))
(rf/reg-event-db ::schedule-edit (fn [db [_ k v]] (assoc-in db [:pipelines :schedule-form k] v)))

(rf/reg-event-fx
 ::save-schedule
 (fn [{:keys [db]} _]
   (let [id (get-in db [:pipelines :draft :id])
         f (get-in db [:pipelines :schedule-form])]
     (try
       (let [params (js->clj (js/JSON.parse (or (:params-text f) "{}")) :keywordize-keys true)]
         {:db (assoc-in db [:pipelines :busy] :schedule)
          :http {:method "PUT" :url (str "/pipelines/" id "/schedule")
                 :body {:interval_minutes (:interval_minutes f) :enabled (:enabled f) :params params}
                 :on-ok [::schedule-saved] :on-err [::schedule-failed]}})
       (catch :default _ {:toast [:error "调度参数必须是合法 JSON 对象"]})))))

(rf/reg-event-fx
 ::schedule-saved
 (fn [{:keys [db]} [_ s]]
   {:db (-> db (assoc-in [:pipelines :busy] nil)
            (assoc-in [:pipelines :schedule-open?] false)
            (assoc-in [:pipelines :schedule] s))
    :toast [:success "编排调度已保存"]}))

(rf/reg-event-fx
 ::delete-schedule
 (fn [{:keys [db]} _]
   (let [id (get-in db [:pipelines :draft :id])]
     {:http {:method "DELETE" :url (str "/pipelines/" id "/schedule")
             :on-ok [::schedule-deleted] :on-err [::schedule-failed]}})))

(rf/reg-event-fx
 ::schedule-deleted
 (fn [{:keys [db]} _]
   {:db (-> db (assoc-in [:pipelines :schedule] nil)
            (assoc-in [:pipelines :schedule-open?] false))
    :toast [:success "编排调度已删除"]}))

(rf/reg-event-fx
 ::schedule-failed
 (fn [{:keys [db]} [_ e]]
   (let [msg (err-msg e)]
     {:db (-> db (assoc-in [:pipelines :busy] nil) (assoc-in [:pipelines :error] msg))
      :toast [:error msg]})))

(rf/reg-event-db
 ::select-node
 (fn [db [_ id]]
   (-> db
       (assoc-in [:pipelines :selected] id)
       (assoc-in [:pipelines :connecting] nil))))

;; ---------------------------------------------------------------- 画布编辑
(rf/reg-event-db
 ::add-node
 (fn [db [_ type pos]]
   (let [g (add-node (get-in db [:pipelines :draft :graph] (empty-graph)) type pos)
         id (-> g :nodes last :id)]
     (-> db
         (assoc-in [:pipelines :draft :graph] g)
         (assoc-in [:pipelines :selected] id)
         (assoc-in [:pipelines :error] nil)))))

(rf/reg-event-db
 ::move-node
 (fn [db [_ id x y]]
   (let [g (get-in db [:pipelines :draft :graph])
         g (update g :nodes
                   (fn [ns*]
                     (mapv (fn [n]
                             (if (= id (:id n))
                               (assoc n :x (max 0 (min 1700 x)) :y (max 0 (min 900 y)))
                               n))
                           ns*)))]
     (assoc-in db [:pipelines :draft :graph] g))))

(rf/reg-event-db
 ::delete-node
 (fn [db [_ id]]
   (let [g (get-in db [:pipelines :draft :graph])
         g (-> g
               (update :nodes (fn [ns*] (vec (remove #(= id (:id %)) ns*))))
               (update :edges (fn [es] (vec (remove #(or (= id (:source %)) (= id (:target %))) es)))))]
     (-> db
         (assoc-in [:pipelines :draft :graph] g)
         (assoc-in [:pipelines :selected] nil)
         (assoc-in [:pipelines :connecting] nil)))))

(rf/reg-event-db
 ::update-config
 (fn [db [_ id k v]]
   (let [g (update-in (get-in db [:pipelines :draft :graph]) [:nodes]
                      (fn [ns*] (mapv (fn [n] (if (= id (:id n))
                                                (assoc-in n [:config k] v)
                                                n)) ns*)))]
     (assoc-in db [:pipelines :draft :graph] g))))

(rf/reg-event-db
 ::start-connect
 (fn [db [_ id]]
   (assoc-in db [:pipelines :connecting]
             (when-not (= id (get-in db [:pipelines :connecting])) id))))

(rf/reg-event-db
 ::cancel-connect
 (fn [db _] (assoc-in db [:pipelines :connecting] nil)))

(rf/reg-event-db
 ::connect
 (fn [db [_ {:keys [source target handle]}]]
   (let [g (get-in db [:pipelines :draft :graph])
         nodes (:nodes g)
         by-id (into {} (map (juxt :id identity)) nodes)
         s (by-id source) t (by-id target)]
     (if (or (nil? s) (nil? t) (= source target)
             (= "output" (:type s)) (= "source" (:type t)))
       (assoc-in db [:pipelines :connecting] nil)
       (let [incoming (filter #(and (= target (:target %))
                                    (or (nil? handle) (= handle (:target_handle %))))
                              (:edges g))
             handle (when (= "join" (:type t))
                      (or handle
                          (first (remove (set (map :target_handle (filter #(= target (:target %)) (:edges g))))
                                         ["left" "right"]))
                          "left"))
             keep-edge? (fn [e]
                          (not (or (= source (:source e))
                                   (and (= target (:target e))
                                        (or (nil? handle) (= handle (:target_handle e)))))))
             edges (->> (:edges g) (filter keep-edge?) vec)
             edges (conj edges (cond-> {:id (uid "e") :source source :target target}
                                 handle (assoc :target_handle handle)))]
         (-> db
             (assoc-in [:pipelines :draft :graph :edges] edges)
             (assoc-in [:pipelines :connecting] nil)
             (assoc-in [:pipelines :selected] target)
             (assoc-in [:pipelines :error] nil)))))))

(rf/reg-event-db
 ::disconnect
 (fn [db [_ edge-id]]
   (update-in db [:pipelines :draft :graph :edges]
              (fn [es] (vec (remove #(= edge-id (:id %)) es))))))

;; ---------------------------------------------------------------- 数据源表参考
(rf/reg-event-fx
 ::load-tables
 (fn [{:keys [db]} [_ code]]
   (let [ds (some #(when (= code (:code %)) %) (get-in db [:pipelines :datasources]))]
     (if (and ds (:id ds) (contains? #{"postgresql" "mysql" "kingbase" "dm8" "dm"} (:type ds)))
       {:http {:url (str "/datasources/" (:id ds) "/tables")
               :on-ok [::tables-loaded code] :on-err [::tables-failed]}}
       {}))))

(rf/reg-event-db
 ::tables-loaded
 (fn [db [_ code r]]
   (assoc-in db [:pipelines :tables code] (:items r))))

(rf/reg-event-db
 ::tables-failed
 (fn [db _] db))

;; ---------------------------------------------------------------- 保存 / 删除
(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} _]
   (let [{:keys [id code name graph status description]} (get-in db [:pipelines :draft])
         body {:code code :name name :description description :graph graph :status status}]
     (cond
       (and (nil? id) (or (empty? (or code "")) (empty? (or name ""))))
       {:db (assoc-in db [:pipelines :error] "请先填写编排名称与编码") :toast [:error "请先填写编排名称与编码"]}

       :else
       {:db (assoc-in db [:pipelines :busy] :save)
        :http (if id
                {:method "PATCH" :url (str "/pipelines/" id) :body body
                 :on-ok [::saved] :on-err [::save-failed]}
                {:method "POST" :url "/pipelines" :body body
                 :on-ok [::saved] :on-err [::save-failed]})}))))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} [_ p]]
   {:db (-> db
            (assoc-in [:pipelines :busy] nil)
            (assoc-in [:pipelines :current] p)
            (assoc-in [:pipelines :draft] {:id (:id p) :code (:code p) :name (:name p)
                                          :description (:description p)
                                          :status (:status p) :graph (:graph p)})
            (assoc-in [:pipelines :error] nil))
    :fx [[:toast [:success (str "编排已保存 (rev " (:revision p) ")")]]
         [:dispatch [::load-list]]]}))

(rf/reg-event-db
 ::save-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :busy] nil)
       (assoc-in [:pipelines :error] (err-msg e)))))

(rf/reg-event-fx
 ::delete
 (fn [{:keys [db]} [_ id]]
   {:http {:method "DELETE" :url (str "/pipelines/" id)
           :on-ok [::deleted id] :on-err [::delete-failed]}}))

(rf/reg-event-fx
 ::deleted
 (fn [{:keys [db]} [_ id _]]
   {:db (-> db
            (update-in [:pipelines :list] (fn [xs] (vec (remove #(= id (:id %)) xs))))
            (cond-> (= id (get-in db [:pipelines :draft :id]))
              (assoc-in [:pipelines :draft] nil)))
    :fx [[:toast [:success "编排已删除"]]
         [:dispatch [::load-list]]]}))

(rf/reg-event-db
 ::delete-failed
 (fn [db [_ e]] (assoc-in db [:pipelines :error] (err-msg e))))

;; ---------------------------------------------------------------- 参数编辑
(rf/reg-event-db
 ::add-param
 (fn [db [_ id]]
   (update-in db [:pipelines :draft :graph :nodes]
              (fn [ns*]
                (mapv (fn [n]
                        (if (= id (:id n))
                          (update-in n [:config :params] conj
                                     {:name (str "param_" (inc (count (get-in n [:config :params]))))
                                      :type "string" :default "" :description ""})
                          n))
                      ns*)))))

(rf/reg-event-db
 ::remove-param
 (fn [db [_ id idx]]
   (update-in db [:pipelines :draft :graph :nodes]
              (fn [ns*]
                (mapv (fn [n]
                        (if (= id (:id n))
                          (update-in n [:config :params]
                                     (fn [ps] (vec (keep-indexed (fn [i p] (when-not (= i idx) p)) ps))))
                          n))
                      ns*)))))

(rf/reg-event-db
 ::update-param
 (fn [db [_ id idx k v]]
   (update-in db [:pipelines :draft :graph :nodes]
              (fn [ns*]
                (mapv (fn [n]
                        (if (= id (:id n))
                          (assoc-in n [:config :params idx k] v)
                          n))
                      ns*)))))

;; ---------------------------------------------------------------- 试算
(defn declared-params [graph]
  (some->> (:nodes graph)
           (filter #(= "output" (:type %)))
           first
           (#(get-in % [:config :params]))
           vec))

(defn- default-params [graph]
  (into {}
        (map (fn [p]
               [(keyword (:name p))
                (let [d (:default p)]
                  (cond (nil? d) "" (boolean? d) (if d "true" "false") :else (str d)))]))
        (declared-params graph)))

(rf/reg-event-fx
 ::open-preview
 (fn [{:keys [db]} [_ mode]]
   (let [saved? (= :saved mode)
         draft (get-in db [:pipelines (if saved? :current :draft)])]
     (if (nil? draft)
       {:db (assoc-in db [:pipelines :error] "请先新建或打开一个编排") :toast [:error "请先新建或打开一个编排"]}
       (let [params (merge (default-params (:graph draft))
                           (get-in db [:pipelines :preview-params]))
             body {:params (into {} (remove (fn [[_ v]] (or (nil? v) (and (string? v) (empty? v)))) params))
                   :limit 100}]
         {:db (-> db
                  (assoc-in [:pipelines :preview-open?] true)
                  (assoc-in [:pipelines :preview-mode] mode)
                  (assoc-in [:pipelines :preview-loading?] true)
                  (assoc-in [:pipelines :preview] nil)
                  (assoc-in [:pipelines :preview-params] params)
                  (assoc-in [:pipelines :error] nil))
          :http {:method "POST" :url (if saved? (str "/pipelines/" (:id draft) "/run") "/pipelines/0/preview")
                 :body (cond-> body (not saved?) (assoc :graph (:graph draft)))
                 :on-ok [::preview-loaded] :on-err [::preview-failed]}})))))

(rf/reg-event-db
 ::preview-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:pipelines :preview-loading?] false)
       (assoc-in [:pipelines :preview] r))))

(rf/reg-event-db
 ::preview-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :preview-loading?] false)
       (assoc-in [:pipelines :preview] {:error (err-msg e)}))))

(rf/reg-event-db
 ::close-preview
 (fn [db _] (assoc-in db [:pipelines :preview-open?] false)))

(rf/reg-event-db
 ::set-preview-param
 (fn [db [_ k v]]
   (assoc-in db [:pipelines :preview-params k] v)))

;; ---------------------------------------------------------------- 发布 / API
(rf/reg-event-fx
 ::open-publish
 (fn [{:keys [db]} _]
   (let [draft (get-in db [:pipelines :draft])]
     (if (nil? (:id draft))
       {:db (assoc-in db [:pipelines :error] "请先保存编排, 再发布数据 API") :toast [:error "请先保存编排, 再发布数据 API"]}
       {:db (-> db
                (assoc-in [:pipelines :publish-open?] true)
                (assoc-in [:pipelines :published] nil)
                (assoc-in [:pipelines :publish-form]
                          {:slug (:code draft) :name (:name draft)
                           :description (:description draft)
                           :max_rows 1000 :timeout_ms 30000 :method "both"}))}))))

(rf/reg-event-db
 ::set-publish
 (fn [db [_ k v]] (assoc-in db [:pipelines :publish-form k] v)))

(rf/reg-event-db
 ::close-publish
 (fn [db _] (assoc-in db [:pipelines :publish-open?] false)))

(rf/reg-event-fx
 ::publish
 (fn [{:keys [db]} _]
   (let [id (get-in db [:pipelines :draft :id])
         form (get-in db [:pipelines :publish-form])]
     {:db (assoc-in db [:pipelines :busy] :publish)
      :http {:method "POST" :url (str "/pipelines/" id "/publish") :body form
             :on-ok [::published] :on-err [::publish-failed]}})))

(rf/reg-event-fx
 ::published
 (fn [{:keys [db]} [_ r]]
   {:db (-> db
            (assoc-in [:pipelines :busy] nil)
            (assoc-in [:pipelines :published] r))
    :fx [[:toast [:success (str "已发布 v" (:version r))]]
         [:dispatch [::load-apis]]
         [:dispatch [::load-list]]]}))

(rf/reg-event-db
 ::publish-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :busy] nil)
       (assoc-in [:pipelines :published] {:error (err-msg e)}))))

(rf/reg-event-fx
 ::load-apis
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:pipelines :apis-loading?] true)
    :http {:url "/data-apis" :on-ok [::apis-loaded] :on-err [::apis-failed]}}))

(rf/reg-event-db
 ::apis-loaded
 (fn [db [_ r]]
   (-> db
       (assoc-in [:pipelines :apis] (:items r))
       (assoc-in [:pipelines :apis-loading?] false))))

(rf/reg-event-db
 ::apis-failed
 (fn [db [_ e]]
   (-> db
       (assoc-in [:pipelines :apis-loading?] false)
       (assoc-in [:pipelines :error] (err-msg e)))))

(rf/reg-event-fx
 ::api-status
 (fn [_ [_ id status]]
   {:http {:method "PATCH" :url (str "/data-apis/" id) :body {:status status}
           :on-ok [::api-updated] :on-err [::api-failed]}}))

(rf/reg-event-fx
 ::api-updated
 (fn [_ _]
   {:fx [[:toast [:success "API 状态已更新"]]
         [:dispatch [::load-apis]]]}))

(rf/reg-event-db
 ::api-failed
 (fn [db [_ e]] (assoc-in db [:pipelines :error] (err-msg e))))

(rf/reg-event-fx
 ::rotate-token
 (fn [_ [_ id]]
   {:http {:method "POST" :url (str "/data-apis/" id "/token")
           :on-ok [::token-rotated] :on-err [::api-failed]}}))

(rf/reg-event-fx
 ::token-rotated
 (fn [{:keys [db]} [_ r]]
   {:db (assoc-in db [:pipelines :api-token] {:id (get-in r [:api :id]) :token (:token r)})
    :fx [[:toast [:success "已重置令牌, 旧令牌立即失效"]]
         [:dispatch [::load-apis]]]}))

(rf/reg-event-db
 ::dismiss-token
 (fn [db _] (assoc-in db [:pipelines :api-token] nil)))

(rf/reg-event-db
 ::dismiss-error
 (fn [db _] (assoc-in db [:pipelines :error] nil)))
