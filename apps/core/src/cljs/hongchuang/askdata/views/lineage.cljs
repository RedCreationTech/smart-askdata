(ns hongchuang.askdata.views.lineage
  (:require [clojure.string :as str]
            [hongchuang.askdata.format :as fmt]
            [hongchuang.askdata.pipelines :as p]
            [hongchuang.askdata.router :as router]
            [hongchuang.askdata.ui :as ui]
            [re-frame.core :as rf]
            [reagent.core :as r]))

(def kinds {"document" "原始文档" "table" "物理表" "pipeline" "治理编排" "release" "发布版本" "api" "已发布 API" "view" "逻辑视图"})

(defn href [kind id] (router/href :asset-lineage {:kind kind :id id}))
(defn- url [kind id] (str "/assets/lineage/" kind "/" id))
(defn- message [err] (or (get-in err [:error :message]) "请求失败，请重试"))

(rf/reg-sub ::state (fn [db _] (:lineage db)))
(rf/reg-event-fx ::open
  (fn [{:keys [db]} [_ kind id]]
    (let [request (str (random-uuid))]
      {:db (assoc db :lineage {:request request :loading true})
       :http {:url (url kind id) :on-ok [::loaded request] :on-err [::failed request]}})))
(rf/reg-event-db ::loaded
  (fn [db [_ request detail]]
    (if (= request (get-in db [:lineage :request]))
      (assoc db :lineage {:detail detail :request request :params {}}) db)))
(rf/reg-event-db ::failed
  (fn [db [_ request err]]
    (if (= request (get-in db [:lineage :request]))
      (assoc db :lineage {:error (message err)}) db)))
(rf/reg-event-db ::param
  (fn [db [_ field value]]
    (update db :lineage #(-> % (assoc-in [:params field] value) (dissoc :run :running :run-error :run-id)))))
(rf/reg-event-fx ::replay
  (fn [{:keys [db]} [_ step]]
    (let [{:keys [detail params]} (:lineage db)
          {:keys [kind id revision version]} (:asset detail)
          rid (str (random-uuid))]
      {:db (update db :lineage #(-> % (dissoc :run :run-error) (assoc :running true :step step :run-id rid)))
       :http {:method "POST" :url (str (url kind id) "/records")
              :body {:revision (or revision version) :step step
                     :params (into {} (remove (comp str/blank? val)) params)}
              :on-ok [::ran rid] :on-err [::run-failed rid]}})))
(rf/reg-event-db ::ran
  (fn [db [_ rid out]]
    (if (= rid (get-in db [:lineage :run-id])) (update db :lineage merge {:running false :run out}) db)))
(rf/reg-event-db ::run-failed
  (fn [db [_ rid err]]
    (if (= rid (get-in db [:lineage :run-id])) (update db :lineage merge {:running false :run-error (message err)}) db)))

(defn- linked-assets [title neighbors]
  [:section.lt-links [:h3 title]
   (if (seq neighbors)
     (for [{:keys [kind id name identifier relation event_at]} neighbors]
       ^{:key (str kind id relation event_at)}
       [:a.lt-edge {:href (href kind id)}
        [:span.lt-relation (str relation (when event_at (str " · " (fmt/datetime event_at))))]
        [:strong name] [:small (str (kinds kind) " · " identifier)]])
     [:p.lt-muted "暂无可见关联"])])

(defn- rule-summary [{:keys [type config]}]
  (case type
    "source" (str/join "." (remove str/blank? [(:datasource config) (:schema_name config) (:table config)]))
    "logical_view" (:view_code config)
    ("filter" "quality") (:condition config)
    "deduplicate" (str "按 " (:keys config) " 分组，优先保留 " (:order_by config))
    "select" (:columns config)
    "derive" (:expressions config)
    "join" (str (:how config) " · " (:left_key config) " = " (:right_key config))
    "aggregate" (str (:group_by config) " · " (:metrics config))
    "sort" (str (:by config) " · 前 " (:limit config 1000) " 行")
    "output" "返回治理结果" nil))

(defn- result [{:keys [rows columns decision checked_at truncated warnings]}]
  (r/with-let [query (r/atom "")]
    (let [visible (filterv #(str/includes? (str/lower-case (str/join " " %)) (str/lower-case @query)) rows)]
      [:div.lt-result
       [:h4 "记录核对"]
       [:p (str "按当前可见业务数据复算于 " (fmt/datetime checked_at) " · 返回 " (count rows) " 行"
                (when truncated "（仅显示前 100 行）")
                (when decision (let [counts (frequencies (map first rows))]
                                 (str " · 样本保留 " (get counts "保留" 0) " 行，剔除 " (get counts "剔除" 0) " 行"))))]
       (for [w warnings] ^{:key (str w)} [:p (str w)])
       [:input.lt-input {:aria-label "查找样本记录" :placeholder "在本次结果中查找批号或字段值"
                         :value @query :on-change #(reset! query (.. % -target -value))}]
       [:div.lt-scroll [:table [:thead [:tr (for [[i c] (map-indexed vector columns)]
                                              ^{:key i} [:th (if (and decision (zero? i)) "规则判定" (:name c))])]]
                        [:tbody (for [[i row] (map-indexed vector visible)]
                                  ^{:key i} [:tr (for [[j cell] (map-indexed vector row)]
                                                   ^{:key j} [:td {:class (when (and decision (zero? j))
                                                                            (if (= cell "剔除") "lt-drop" "lt-keep"))}
                                                              (if (nil? cell) "∅" (str cell))])])]]]
       (when (empty? visible) [:p.lt-muted "没有匹配记录"])])))

(defn- rule-panel [{:keys [detail step params run running run-error]}]
  [:section.lt-rules [:h3 "治理规则与记录"]
   (when (seq (:params detail))
     [:div.lt-params (for [{:keys [name default required type]} (:params detail)]
                       ^{:key name} [:label (str name (when required " *"))
                                     [:input.lt-input {:aria-label name :value (get params name "")
                                                       :placeholder (if (some? default) (str "默认 " default) type)
                                                       :on-change #(rf/dispatch [::param name (.. % -target -value)])}]])])
   [:div.lt-step-list
    (for [{:keys [id type parents] :as n} (:steps detail)]
      ^{:key id}
      [:div.lt-step {:class (when (= id step) "lt-selected")}
       [:div [:strong (get p/node-labels type (if (= type "logical_view") "逻辑视图" type))]
        [:small (str id (when (seq parents) (str " ← " (str/join "、" parents))))]]
       [:code (rule-summary n)]
       [:button {:type "button" :aria-label (str "查看记录 " id) :disabled (and running (= id step))
                 :on-click #(rf/dispatch [::replay id])} (if (and running (= id step)) "复算中…" "查看记录")]])]
   (when run-error [:> ui/Alert {:type "error" :showIcon true :title run-error}])
   (when run ^{:key step} [result run])])

(defn page []
  (let [{:keys [loading detail error] :as state} @(rf/subscribe [::state])
        {:keys [kind name identifier owner at revision version pipeline_revision current id]} (:asset detail)]
    [:main.lt-page
     [:a {:href (router/href :assets)} "← 资产目录"]
     [:h2 "上下游追溯"]
     (cond loading [:> ui/Spin] error [:> ui/Alert {:type "error" :showIcon true :title error}]
           detail [:<> [:header.lt-heading
                        [:p.lt-relation (kinds kind)] [:h3 name] [:code identifier]
                        [:div.lt-meta
                         (when owner [:span (str (case kind "document" "上传人" ("release" "api") "发布人" "维护人") " · " owner)])
                         (when revision [:span (str "当前修订 r" revision)])
                         (when version [:span (str "发布版本 v" version)])
                         (when pipeline_revision [:span (str "编排修订 r" pipeline_revision)])
                         (when (= "release" kind) [:span (if current "当前生效" "历史版本")])
                         (when at [:span (fmt/datetime at)])
                         (when (= kind "document")
                           [:a {:href (str "/api/v1/parse/documents/" id "/original")} "下载原件"])]]
                   [:div.lt-directions [linked-assets "上游来源" (:upstream detail)]
                    [linked-assets "下游去向" (:downstream detail)]]
                   (when (contains? detail :calls)
                     [:section.lt-calls
                      [:h3 "本版本最近调用"]
                      (if (seq (:calls detail))
                        [:ul (for [[i c] (map-indexed vector (:calls detail))]
                               ^{:key i} [:li (str (fmt/datetime (:at c)) " · v" (:version c)
                                                   (when (:auth_mode c) (str " · " (if (= "account" (:auth_mode c)) (:caller_name c) "外部令牌")
                                                                             " · " (str/upper-case (or (:method c) ""))))
                                                   " · 返回 " (:row_count c) " 行 · " (:elapsed_ms c) " ms")])]
                        [:p.lt-muted "尚无带版本号的调用记录"])])
                   (when (seq (:steps detail)) [rule-panel state])])]))
