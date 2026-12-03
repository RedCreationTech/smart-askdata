(ns hongchuang.askdata.sources
  "数据源页面的状态与事件 (06 §3.7): 列表、新建向导、详情 (表结构 / 样例数据)、从选中的表生成语义草稿。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message])
                       (when (:humanized e) "请求参数不正确")
                       "请求失败"))

(def types [["postgresql" "PostgreSQL" 5432] ["mysql" "MySQL" 3306]
            ["dameng" "达梦 DM8" 5236] ["kingbase" "金仓 KingbaseES" 54321]
            ["neo4j" "Neo4j 图数据库" 7687] ["sqlite" "SQLite 单文件库" 0]])
(def default-port (into {} (map (juxt first last)) types))
(def type-label (into {} (map (juxt first second)) types))
(def code-re #"^[a-z][a-z0-9_]{1,30}$")

;; 每种类型要填哪些连接字段 (和 Core datasource/required-fields 同一张表); 未列出的类型 = 五项全填。
(def conn-fields {"neo4j" #{:host :port :user :password} "sqlite" #{:database}})

(defn needs? [type k]
  (if-let [s (get conn-fields type)] (s k) true))

(defn blank-form []
  {:type "postgresql" :name "" :code "" :host "" :port 5432 :database "" :user "" :password ""})

(defn form-errors
  "向导第一步的本地校验, 必填项按类型取 needs?; 编辑时编码与类型不可改, 密码可留空。"
  [{:keys [name code host port database user password type]} edit?]
  (cond-> {}
    (str/blank? name) (assoc :name "请填写名称")
    (and (not edit?) (not (re-matches code-re (str code)))) (assoc :code "小写字母开头, 2–31 位小写字母、数字或下划线")
    (and (needs? type :host) (str/blank? host)) (assoc :host "请填写主机")
    (and (needs? type :port) (not (pos-int? port))) (assoc :port "请填写端口")
    (and (needs? type :database) (str/blank? database))
    (assoc :database (if (= "sqlite" type) "请填写数据库文件的绝对路径" "请填写数据库名"))
    (and (needs? type :user) (str/blank? user)) (assoc :user "请填写用户名")
    (and (not edit?) (needs? type :password) (str/blank? password)) (assoc :password "请填写密码")))

(defn- conn-of [{:keys [type] :as f}]
  (select-keys f (if (= "sqlite" type) [:database] [:host :port :database :user])))

;; ---------------------------------------------------------------- 列表
(rf/reg-event-fx
 ::load-list
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:sources :loading?] true)
    :http {:url "/datasources" :on-ok [::list-loaded] :on-err [::list-failed]}}))

(rf/reg-event-db ::list-loaded (fn [db [_ r]] (update db :sources assoc :items (:items r) :loading? false :error nil)))
(rf/reg-event-fx
 ::list-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update db :sources assoc :loading? false :error (err-msg e))
    :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 新建向导 / 编辑
(rf/reg-event-db
 ::open-wizard
 (fn [db [_ ds]]
   (assoc-in db [:sources :wizard]
             {:open? true :step 0 :touched? false :test nil :saving? false :scan nil :error nil
              :edit-id (:id ds)
              :form (if ds
                      (merge (blank-form) (select-keys ds [:type :name :code]) (:conn ds) {:password ""})
                      (blank-form))})))

(rf/reg-event-db ::close-wizard (fn [db _] (assoc-in db [:sources :wizard :open?] false)))

(rf/reg-event-db
 ::wizard-edit
 (fn [db [_ k v]]
   (update-in db [:sources :wizard]
              (fn [w]
                (cond-> (assoc-in w [:form k] v)
                  ;; 改连接信息后, 之前的测试结果作废
                  (#{:type :host :port :database :user :password} k) (assoc :test nil)
                  ;; 切换类型时, 端口还是默认值就跟着换
                  (and (= k :type) (= (get-in w [:form :port]) (default-port (get-in w [:form :type]))))
                  (assoc-in [:form :port] (default-port v)))))))

(rf/reg-event-db
 ::wizard-step
 (fn [db [_ step]]
   (let [{:keys [form edit-id]} (get-in db [:sources :wizard])]
     (if (and (pos? step) (seq (form-errors form (some? edit-id))))
       (assoc-in db [:sources :wizard :touched?] true)
       (assoc-in db [:sources :wizard :step] step)))))

(rf/reg-event-fx
 ::test-config
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:sources :wizard])
         token (random-uuid)]
     {:db (assoc-in db [:sources :wizard :test] {:loading? true :request-id token})
      :http {:method "POST" :url "/datasource-tests"
             :body {:type (:type form) :conn (conn-of form) :password (:password form)}
             :on-ok [::config-tested token] :on-err [::config-test-failed token]}})))

(defn- test-notification [r]
  [(if (:ok r) (if (:readonly r) :success :warning) :error)
   {:key "datasource-test"
    :message (if (:ok r) (str "连接成功 · " (:latency_ms r) " ms") "连接失败")
    :description (if (:ok r)
                   (str "版本: " (:version r) "；" (:readonly_detail r))
                   (:error r))}])

(rf/reg-event-fx
 ::config-tested
 (fn [{:keys [db]} [_ token r]]
   (if (= token (get-in db [:sources :wizard :test :request-id]))
     {:db (assoc-in db [:sources :wizard :test] {:result r}) :notification (test-notification r)}
     {:db db})))
(rf/reg-event-fx
 ::config-test-failed
 (fn [{:keys [db]} [_ token e]]
   (let [r {:ok false :error (err-msg e)}]
     (if (= token (get-in db [:sources :wizard :test :request-id]))
       {:db (assoc-in db [:sources :wizard :test] {:result r}) :notification (test-notification r)}
       {:db db}))))

(rf/reg-event-fx
 ::create
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:sources :wizard])]
     {:db (update-in db [:sources :wizard] assoc :saving? true :error nil)
      :http {:method "POST" :url "/datasources"
             :body {:code (str/trim (:code form)) :name (:name form) :type (:type form)
                    :conn (conn-of form) :password (:password form)}
             :on-ok [::created] :on-err [::save-failed]}})))

(rf/reg-event-fx
 ::created
 (fn [{:keys [db]} [_ ds]]
   {:db (update-in db [:sources :wizard] assoc :saving? false :created ds :scan {:loading? true})
    :fx [[:dispatch [::load-list]]
         [:http {:method "POST" :url (str "/datasources/" (:id ds) "/introspect")
                 :on-ok [::scan-started (:id ds) :wizard] :on-err [::wizard-scan-failed]}]]}))

(rf/reg-event-db ::wizard-scanned (fn [db [_ r]] (assoc-in db [:sources :wizard :scan] {:summary r})))
(rf/reg-event-db ::wizard-scan-failed (fn [db [_ e]] (assoc-in db [:sources :wizard :scan] {:error (err-msg e)})))
(rf/reg-event-db ::save-failed (fn [db [_ e]] (update-in db [:sources :wizard] assoc :saving? false :error (err-msg e))))

(rf/reg-event-fx
 ::save-edit
 (fn [{:keys [db]} _]
   (let [{:keys [form edit-id]} (get-in db [:sources :wizard])]
     (if (seq (form-errors form true))
       {:db (assoc-in db [:sources :wizard :touched?] true)}
       {:db (update-in db [:sources :wizard] assoc :saving? true :error nil)
        :http {:method "PATCH" :url (str "/datasources/" edit-id)
               :body (cond-> {:name (:name form) :conn (conn-of form)}
                       (not (str/blank? (:password form))) (assoc :password (:password form)))
               :on-ok [::edited] :on-err [::save-failed]}}))))

(rf/reg-event-fx
 ::edited
 (fn [{:keys [db]} [_ ds]]
   {:db (-> db
            (assoc-in [:sources :wizard] {:open? false})
            (assoc-in [:sources :detail :ds] ds))
    :toast [:success "已保存, 正在重新测试连接"]
    :dispatch [::test-saved (:id ds)]}))

;; ---------------------------------------------------------------- 详情
(rf/reg-event-fx
 ::load-detail
 (fn [{:keys [db]} [_ id]]
   (let [same? (= id (get-in db [:sources :detail :id]))]
     {:db (assoc-in db [:sources :detail]
                    (if same?
                      (assoc (get-in db [:sources :detail]) :loading? true)
                      {:id id :loading? true :q "" :checked [] :tab "columns"}))
      :fx [[:http {:url (str "/datasources/" id) :on-ok [::detail-loaded id] :on-err [::detail-failed id]}]
           [:dispatch [::load-tables id]]
           [:dispatch [::load-scans id]]]})))

(rf/reg-event-db
 ::detail-loaded
 (fn [db [_ id ds]]
   (cond-> db (= id (get-in db [:sources :detail :id])) (update-in [:sources :detail] assoc :ds ds :loading? false :error nil))))

(rf/reg-event-db
 ::detail-failed
 (fn [db [_ id e]]
   (cond-> db (= id (get-in db [:sources :detail :id])) (update-in [:sources :detail] assoc :loading? false :error (err-msg e)))))

(rf/reg-event-fx
 ::load-tables
 (fn [{:keys [db]} [_ id]]
   {:db (assoc-in db [:sources :detail :tables-loading?] true)
    :http {:url (str "/datasources/" id "/tables") :on-ok [::tables-loaded id] :on-err [::detail-failed id]}}))

(rf/reg-event-fx
 ::tables-loaded
 (fn [{:keys [db]} [_ id r]]
   (when (= id (get-in db [:sources :detail :id]))
     (let [items (:items r)
           current (get-in db [:sources :detail :table-id])
           keep? (some #(= current (:id %)) items)]
       {:db (update-in db [:sources :detail] assoc :tables items :tables-loading? false
                       :checked (vec (filter (set (map :id items)) (get-in db [:sources :detail :checked]))))
        :fx [(cond
               keep? [:dispatch [::select-table current]]
               (seq items) [:dispatch [::select-table (:id (first items))]])]}))))

(rf/reg-event-db ::set-q (fn [db [_ q]] (assoc-in db [:sources :detail :q] q)))
(rf/reg-event-db ::check (fn [db [_ ids]] (assoc-in db [:sources :detail :checked] (vec ids))))

(rf/reg-event-fx
 ::select-table
 (fn [{:keys [db]} [_ tid]]
   (let [changed? (not= tid (get-in db [:sources :detail :table-id]))]
     {:db (update-in db [:sources :detail] merge
                     {:table-id tid :table-loading? true}
                     (when changed? {:sample nil :profile nil :table nil}))
      :fx [[:http {:url (str "/tables/" tid) :on-ok [::table-loaded tid] :on-err [::table-failed tid]}]
           (when (and changed? (= "sample" (get-in db [:sources :detail :tab])))
             [:dispatch [::load-sample tid]])
           (when (and changed? (= "profile" (get-in db [:sources :detail :tab])))
             [:dispatch [::load-profile tid]])]})))

(rf/reg-event-db
 ::table-loaded
 (fn [db [_ tid t]]
   (cond-> db (= tid (get-in db [:sources :detail :table-id])) (update-in [:sources :detail] assoc :table t :table-loading? false))))

(rf/reg-event-db
 ::table-failed
 (fn [db [_ tid e]]
   (cond-> db (= tid (get-in db [:sources :detail :table-id]))
     (update-in [:sources :detail] assoc :table-loading? false :table {:error (err-msg e)}))))

(rf/reg-event-fx
 ::set-tab
 (fn [{:keys [db]} [_ tab]]
   (let [{:keys [table-id sample profile]} (get-in db [:sources :detail])]
     {:db (assoc-in db [:sources :detail :tab] tab)
      :fx [(when (and (= tab "sample") table-id (nil? sample)) [:dispatch [::load-sample table-id]])
           (when (and (= tab "profile") table-id (nil? profile)) [:dispatch [::load-profile table-id]])]})))

(rf/reg-event-fx
 ::load-sample
 (fn [{:keys [db]} [_ tid requested-offset]]
   (let [offset (max 0 (or requested-offset 0))]
     {:db (assoc-in db [:sources :detail :sample] {:loading? true :table-id tid :offset offset})
      :http {:url (str "/tables/" tid "/sample?limit=20&offset=" offset)
             :on-ok [::sample-loaded tid offset] :on-err [::sample-failed tid offset]}})))

(rf/reg-event-db
 ::sample-loaded
 (fn [db [_ tid offset r]]
   (cond-> db (and (= tid (get-in db [:sources :detail :table-id]))
                   (= offset (get-in db [:sources :detail :sample :offset])))
     (assoc-in [:sources :detail :sample] {:table-id tid :offset offset :data r}))))

(rf/reg-event-db
 ::sample-failed
 (fn [db [_ tid offset e]]
   (cond-> db (and (= tid (get-in db [:sources :detail :table-id]))
                   (= offset (get-in db [:sources :detail :sample :offset])))
     (assoc-in [:sources :detail :sample] {:table-id tid :offset offset :error (err-msg e)}))))

(rf/reg-event-fx
 ::load-profile
 (fn [{:keys [db]} [_ tid]]
   {:db (assoc-in db [:sources :detail :profile] {:loading? true :table-id tid})
    :http {:method "POST" :url (str "/tables/" tid "/profile") :body {}
           :on-ok [::profile-loaded tid] :on-err [::profile-failed tid]}}))

(rf/reg-event-db
 ::profile-loaded
 (fn [db [_ tid r]]
   (cond-> db (= tid (get-in db [:sources :detail :table-id]))
     (assoc-in [:sources :detail :profile] {:table-id tid :data r}))))

(rf/reg-event-db
 ::profile-failed
 (fn [db [_ tid e]]
   (cond-> db (= tid (get-in db [:sources :detail :table-id]))
     (assoc-in [:sources :detail :profile] {:table-id tid :error (err-msg e)}))))

;; ---------------------------------------------------------------- 测试 / 扫描 (已保存的数据源)
(rf/reg-event-fx
 ::test-saved
 (fn [{:keys [db]} [_ id]]
   {:db (-> db (update-in [:sources :detail] dissoc :connection-test)
            (assoc-in [:sources :detail :busy :test] true))
    :http {:method "POST" :url (str "/datasources/" id "/test") :on-ok [::saved-tested id] :on-err [::busy-failed :test]}}))

(rf/reg-event-fx
 ::saved-tested
 (fn [{:keys [db]} [_ id r]]
   {:db (cond-> db (= id (get-in db [:sources :detail :id]))
          (update-in [:sources :detail] #(-> % (update :busy dissoc :test) (assoc :connection-test r))))
    :toast (if (:ok r)
             [(if (:readonly r) :success :warning)
              (str "连接成功 · " (:latency_ms r) " ms" (when-not (:readonly r) (str " · " (:readonly_detail r))))]
             [:error (str "连接失败: " (:error r))])
    :fx [[:http {:url (str "/datasources/" id) :on-ok [::detail-loaded id]}]]}))

(rf/reg-event-fx
 ::busy-failed
 (fn [{:keys [db]} [_ k e]]
   {:db (update-in db [:sources :detail :busy] dissoc k)
    :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::scan
 (fn [{:keys [db]} [_ id]]
   {:db (assoc-in db [:sources :detail :busy :scan] true)
    :http {:method "POST" :url (str "/datasources/" id "/introspect")
           :on-ok [::scan-started id :detail] :on-err [::scan-failed id]}}))

;; 扫描是后台任务 (202 + 扫描记录): 轮询到结束; 离开页面也会在后台完成
(rf/reg-event-fx
 ::scan-started
 (fn [_ [_ id where scan]]
   {:dispatch-later {:ms 1000 :dispatch [::poll-scan id where (:id scan)]}}))

(rf/reg-event-fx
 ::poll-scan
 (fn [_ [_ id where sid]]
   {:http {:url (str "/datasources/" id "/scans/" sid) :on-ok [::scan-polled id where]
           :on-err (if (= where :wizard) [::wizard-scan-failed] [::scan-failed id])}}))

(rf/reg-event-fx
 ::scan-polled
 (fn [{:keys [db]} [_ id where scan]]
   (case (:status scan)
     "running" {:dispatch-later {:ms 1500 :dispatch [::poll-scan id where (:id scan)]}}
     "failed" (if (= where :wizard)
                {:dispatch [::wizard-scan-failed {:error {:message (:error scan)}}]}
                {:dispatch [::scan-failed id {:error {:message (:error scan)}}]})
     (if (= where :wizard)
       {:dispatch [::wizard-scanned (:summary scan)]}
       {:dispatch [::scanned id scan]}))))

(rf/reg-event-fx
 ::scanned
 (fn [{:keys [db]} [_ id scan]]
   (let [{:keys [tables columns profile_errors changes impacts]} (:summary scan)
         changed? (pos? (or changes 0))]
     {:db (cond-> (update-in db [:sources :detail :busy] dissoc :scan)
            ;; 表结构有变化时直接打开变化对话框
            (and changed? (= id (get-in db [:sources :detail :id]))) (assoc-in [:sources :detail :scan-view] scan))
      :toast [(if (or changed? (seq profile_errors)) :warning :success)
              (str "扫描完成: " tables " 张表, " columns " 个字段"
                   (when changed? (str "; 表结构有 " changes " 处变化" (when (pos? (or impacts 0)) (str ", " impacts " 个语义对象受影响"))))
                   (when (seq profile_errors) (str "; " (count profile_errors) " 张表未能取样")))]
      :fx (cond-> [[:dispatch [::load-detail id]]]
            (seq (:changes scan))
            (conj [:http {:method "POST" :url "/semantic/ontology/evolution"
                          :body {:changes (:changes scan) :impacts (vec (:impacts scan))}
                          :on-ok [::evolution-loaded (:id scan)]
                          :on-err [::evolution-failed]}]))})))

(rf/reg-event-fx
 ::load-scans
 (fn [_ [_ id]]
   {:http {:url (str "/datasources/" id "/scans?limit=10") :on-ok [::scans-loaded id]}}))

(rf/reg-event-fx
 ::scans-loaded
 (fn [{:keys [db]} [_ id r]]
   (when (= id (get-in db [:sources :detail :id]))
     (let [latest (first (:items r))
           follow? (and (= "running" (:status latest)) (not (get-in db [:sources :detail :busy :scan])))]
       ;; 打开详情时已有扫描在跑 (别人发起的, 或离开页面前发起的): 接着轮询
       (cond-> {:db (assoc-in db [:sources :detail :scans] (:items r))}
         follow? (-> (update :db assoc-in [:sources :detail :busy :scan] true)
                     (assoc :dispatch [::poll-scan id :detail (:id latest)])))))))

(rf/reg-event-db ::show-scans (fn [db [_ on?]] (assoc-in db [:sources :detail :scans-open?] on?)))

(rf/reg-event-fx
 ::view-scan
 (fn [{:keys [db]} [_ scan]]
   (cond-> {:db (assoc-in db [:sources :detail :scan-view] scan)}
     (and scan (seq (:changes scan)) (nil? (:evolution scan)))
     (assoc :http {:method "POST" :url "/semantic/ontology/evolution"
                   :body {:changes (:changes scan) :impacts (vec (:impacts scan))}
                   :on-ok [::evolution-loaded (:id scan)]
                   :on-err [::evolution-failed]}))))

(rf/reg-event-db
 ::evolution-loaded
 (fn [db [_ scan-id plan]]
   (if (= scan-id (get-in db [:sources :detail :scan-view :id]))
     (assoc-in db [:sources :detail :scan-view :evolution] plan)
     db)))

(rf/reg-event-fx
 ::evolution-failed
 (fn [_ [_ e]] {:toast [:error (str "本体演进提案生成失败: " (err-msg e))]}))

(rf/reg-event-fx
 ::scan-failed
 (fn [{:keys [db]} [_ id e]]
   {:db (update-in db [:sources :detail :busy] dissoc :scan)
    :toast [:error (str "扫描失败: " (err-msg e))]
    :fx [[:http {:url (str "/datasources/" id) :on-ok [::detail-loaded id]}]]}))

(rf/reg-event-fx
 ::delete
 (fn [{:keys [db]} [_ id]]
   {:db (assoc-in db [:sources :detail :busy :delete] true)
    :http {:method "DELETE" :url (str "/datasources/" id) :on-ok [::deleted] :on-err [::busy-failed :delete]}}))

(rf/reg-event-fx
 ::deleted
 (fn [{:keys [db]} [_ r]]
   {:db (assoc-in db [:sources :detail] nil)
    :toast [:success (str "已删除数据源 " (:code r))]
    :dispatch [:hongchuang.askdata.events/navigate :sources {}]}))

;; ---------------------------------------------------------------- 生成语义草稿
(rf/reg-event-fx
 ::bootstrap
 (fn [{:keys [db]} _]
   (let [{:keys [id checked]} (get-in db [:sources :detail])]
     {:db (assoc-in db [:sources :detail :busy :bootstrap] true)
      :http {:method "POST" :url "/semantic/bootstrap" :body {:datasource_id id :table_ids checked}
             :on-ok [::bootstrapped id] :on-err [::busy-failed :bootstrap]}})))

(rf/reg-event-fx
 ::bootstrapped
 (fn [{:keys [db]} [_ id r]]
   {:db (-> db
            (update-in [:sources :detail :busy] dissoc :bootstrap)
            (assoc-in [:sources :detail :result] r)
            (assoc-in [:sources :detail :checked] [])
            ;; 编辑器下拉 (数据集/维度) 需要重新加载
            (update :model dissoc :meta))
    :fx [[:dispatch [::load-tables id]]
         [:http {:url "/semantic/changes" :on-ok [:hongchuang.askdata.model.events/changes-loaded]}]]}))

(rf/reg-event-db ::close-result (fn [db _] (update-in db [:sources :detail] dissoc :result)))

(rf/reg-event-fx
 ::define-metric
 (fn [{:keys [db]} [_ {:keys [dataset column label]}]]
   {:db (-> db
            (update-in [:sources :detail] dissoc :result)
            (assoc-in [:model :prefill] {:ref (str "metric." (-> (str/lower-case column) (str/replace #"[^a-z0-9]+" "_") (str/replace #"^_+|_+$" "")))
                                         :label label :measure {:dataset dataset :agg "sum" :expr column}}))
    :dispatch [:hongchuang.askdata.events/navigate :metric {:ref "new"}]}))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::sources (fn [db _] (:sources db)))
(rf/reg-sub ::wizard :<- [::sources] (fn [s _] (:wizard s)))
(rf/reg-sub ::detail :<- [::sources] (fn [s _] (:detail s)))

(rf/reg-sub
 ::visible-tables
 :<- [::detail]
 (fn [{:keys [tables q]} _]
   (let [q (str/lower-case (str/trim (or q "")))]
     (if (str/blank? q)
       tables
       (filter #(or (str/includes? (str/lower-case (:table_name %)) q)
                    (str/includes? (str/lower-case (or (:comment %) "")) q))
               tables)))))
