(ns hongchuang.askdata.views.ontology
  "动态业务本体：实体、关系、动作的推导、编辑、演进与发布前治理。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.ontology-builder :as ob]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defonce editor (r/atom nil))
(defonce object-search (r/atom ""))

(rf/reg-sub ::state (fn [db _] (get db :ontology {:loading? true})))

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:ontology :loading?] true)
    :http {:url "/semantic/ontology" :on-ok [::loaded] :on-err [::failed]}}))

(rf/reg-event-fx ::loaded
                 (fn [{:keys [db]} [_ data]]
                   {:db (assoc db :ontology (assoc data :loading? false :error nil))
                    :dispatch [::ob/load]}))
(rf/reg-event-db ::failed (fn [db [_ e]] (assoc db :ontology {:loading? false :error (get-in e [:error :message])})))

(rf/reg-event-fx
 ::bootstrap
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:ontology :bootstrapping?] true)
    :http {:method "POST" :url "/semantic/ontology/bootstrap" :body {}
           :on-ok [::bootstrapped] :on-err [::save-failed]}}))

(rf/reg-event-fx
 ::bootstrapped
 (fn [{:keys [db]} [_ out]]
   {:db (assoc-in db [:ontology :bootstrapping?] false)
    :toast [:success (str "已生成 " (:count out) " 个本体草稿，请校验后发布")]
    :dispatch [::load]}))

(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} [_ {:keys [kind definition revision]}]]
   (let [editing? (some? revision)]
     {:db (assoc-in db [:ontology :saving?] true)
      :http {:method (if editing? "PUT" "POST")
             :url (if editing? (str "/semantic/objects/" (:ref definition)) "/semantic/objects")
             :body (if editing? {:definition definition :revision revision :note "本体编辑器修改"}
                               {:kind kind :definition definition})
             :on-ok [::saved] :on-err [::save-failed]}})))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} _]
   (reset! editor nil)
   {:db (assoc-in db [:ontology :saving?] false)
    :toast [:success "本体草稿已保存"]
    :dispatch [::load]}))

(rf/reg-event-fx
 ::save-failed
 (fn [{:keys [db]} [_ e]]
   {:db (-> db (assoc-in [:ontology :saving?] false) (assoc-in [:ontology :bootstrapping?] false))
    :toast [:error (get-in e [:error :message] "操作失败")]}))

(rf/reg-event-fx
 ::execute-action
 (fn [{:keys [db]} [_ ref preview?]]
   {:db (assoc-in db [:ontology :executing] ref)
    :http {:method "POST" :url (str "/semantic/ontology/actions/" (js/encodeURIComponent ref) (if preview? "/preview" "/execute"))
           :body {:params {} :limit 200}
           :on-ok [::action-executed ref] :on-err [::action-failed]}}))

(rf/reg-event-fx
 ::action-executed
 (fn [{:keys [db]} [_ ref out]]
   {:db (-> db (assoc-in [:ontology :executing] nil)
            (assoc-in [:ontology :action-result] out))
    :toast [:success (str "动作 " ref " 已执行，返回 " (get-in out [:result :row_count] 0) " 行")]}))

(rf/reg-event-fx
 ::action-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:ontology :executing] nil)
    :toast [:error (get-in e [:error :message] "动作执行失败")]}))

(rf/reg-event-db ::dismiss-action-result
                 (fn [db _] (assoc-in db [:ontology :action-result] nil)))

(defn- csv [xs] (str/join "," xs))
(defn- split-csv [s] (vec (remove str/blank? (map str/trim (str/split (or s "") #",")))))
(defn- value [e] (.. e -target -value))
(defn- set-editor! [k v] (swap! editor assoc k v) (r/flush))

(defn- open-new! [kind]
  (reset! editor
          (case kind
            "entity" {:kind kind :definition {:ref "entity." :label "" :datasets [] :identity [] :attributes []}}
            "entity_relationship" {:kind kind :definition {:ref "ontrel." :label "" :from "" :to "" :cardinality "many_to_one"}}
            "action" {:kind kind :definition {:ref "action." :label "" :entity "" :kind "query"}}
            nil)))

(defn- open-edit! [object]
  (reset! editor (select-keys object [:kind :definition :revision])))

(def kind-labels {"entity" "实体" "entity_relationship" "实体关系" "action" "业务动作"})
(def kind-colors {"entity" "blue" "entity_relationship" "purple" "action" "green"})

(defn- common-fields [definition]
  [:<>
   [:> ui/FormItem {:label "对象编码" :required true}
    [:> ui/Input {:value (:ref definition) :disabled (some? (:revision @editor))
                  :onChange #(swap! editor assoc-in [:definition :ref] (value %))}]]
   [:> ui/FormItem {:label "业务名称" :required true}
    [:> ui/Input {:value (:label definition)
                  :onChange #(swap! editor assoc-in [:definition :label] (value %))}]]])

(defn- entity-fields [definition]
  [:<>
   [:> ui/FormItem {:label "映射数据集" :required true :extra "多个 ds.* 用逗号分隔，可组合跨源实体"}
    [:> ui/Input {:value (csv (:datasets definition))
                  :onChange #(swap! editor assoc-in [:definition :datasets] (split-csv (value %)))}]]
   [:> ui/FormItem {:label "身份键维度" :extra "如 dim.person_id"}
    [:> ui/Input {:value (csv (:identity definition))
                  :onChange #(swap! editor assoc-in [:definition :identity] (split-csv (value %)))}]]
   [:> ui/FormItem {:label "属性维度" :extra "可在结构变化后动态增删"}
    [:> ui/TextArea {:rows 2 :value (csv (:attributes definition))
                     :onChange #(swap! editor assoc-in [:definition :attributes] (split-csv (value %)))}]]
   [:> ui/FormItem {:label "说明"}
    [:> ui/TextArea {:rows 2 :value (:description definition)
                     :onChange #(swap! editor assoc-in [:definition :description] (value %))}]]])

(defn- relation-fields [definition]
  [:<>
   [:> ui/FormItem {:label "起点实体" :required true}
    [:> ui/Input {:value (:from definition) :onChange #(swap! editor assoc-in [:definition :from] (value %))}]]
   [:> ui/FormItem {:label "终点实体" :required true}
    [:> ui/Input {:value (:to definition) :onChange #(swap! editor assoc-in [:definition :to] (value %))}]]
   [:> ui/FormItem {:label "基数"}
    [:> ui/Select {:value (:cardinality definition) :style {:width "100%"}
                   :options (clj->js (map #(hash-map :value % :label %) ["many_to_one" "one_to_many" "one_to_one" "many_to_many"]))
                   :onChange #(swap! editor assoc-in [:definition :cardinality] %)}]]
   [:> ui/FormItem {:label "语义关系血缘" :extra "可选 rel.*"}
    [:> ui/Input {:value (:via definition)
                  :onChange #(swap! editor assoc-in [:definition :via] (not-empty (value %)))}]]])

(defn- action-fields [definition pipelines]
  [:<>
   [:> ui/FormItem {:label "作用实体" :required true}
    [:> ui/Input {:value (:entity definition) :onChange #(swap! editor assoc-in [:definition :entity] (value %))}]]
   [:> ui/FormItem {:label "动作类型"}
    [:> ui/Select {:value (:kind definition) :style {:width "100%"}
                   :options (clj->js [{:value "query" :label "查询"} {:value "alert" :label "预警"} {:value "dispatch" :label "处置"}])
                   :onChange #(swap! editor assoc-in [:definition :kind] %)}]]
   [:> ui/FormItem {:label "关联指标" :extra "可选 metric.*"}
    [:> ui/Input {:value (:metric definition)
                  :onChange #(swap! editor assoc-in [:definition :metric] (not-empty (value %)))}]]
   [:> ui/FormItem {:label "执行编排" :extra "绑定后可从本体页真实执行；权限、行列策略和审计沿用编排链路"}
    [:> ui/Select {:allowClear true :value (:pipeline_id definition) :style {:width "100%"}
                   :placeholder "选择已保存的低代码编排"
                   :options (clj->js (map (fn [p] {:value (:id p)
                                                   :label (str (:name p) " · " (:code p))}) pipelines))
                   :onChange #(swap! editor assoc-in [:definition :pipeline_id] %)}]]
   [:> ui/FormItem {:label "说明"}
    [:> ui/TextArea {:rows 2 :value (:description definition)
                     :onChange #(swap! editor assoc-in [:definition :description] (value %))}]]])

(defn- editor-modal [saving? pipelines]
  (when-let [{:keys [kind definition] :as state} @editor]
    [:> ui/Modal {:open true :title (str (if (:revision state) "编辑" "新建") (kind-labels kind))
                  :okText "保存草稿" :confirmLoading saving? :destroyOnHidden true
                  :onCancel #(reset! editor nil)
                  :onOk #(rf/dispatch [::save @editor])}
     [:> ui/Alert {:type "info" :showIcon true :style {:marginBottom 16}
                   :title "本体对象进入工作区草稿；校验、版本对比、发布和回滚仍沿用统一语义治理流程。"}]
     [:> ui/Form {:layout "vertical"}
      [common-fields definition]
      (case kind
        "entity" [entity-fields definition]
        "entity_relationship" [relation-fields definition]
        "action" [action-fields definition pipelines]
        nil)]]))

(defn- coverage-card [title {:keys [covered total ratio missing]}]
  [:> ui/Card {:size "small"}
   [:> ui/Statistic {:title title :value (js/Math.round (* 100 (or ratio 0))) :suffix "%"}]
   [:> ui/Progress {:percent (js/Math.round (* 100 (or ratio 0))) :showInfo false}]
   [:> ui/Text {:type "secondary"} (str covered "/" total " 已纳入")]
   (when (seq missing)
     [:div {:style {:marginTop 8}} (for [x (take 4 missing)] ^{:key x} [:> ui/Tag {} x])])])

(def origin-labels
  {"graph_mining" "图挖掘发现" "schema_inference" "Schema 推导"
   "foreign_key_inference" "外键推导" "semantic_relation" "语义关系"})

(def origin-colors
  {"graph_mining" "geekblue" "schema_inference" "cyan"
   "foreign_key_inference" "default" "semantic_relation" "default"})

(defn- origin-tip [definition]
  "来源徽标悬浮内容: 推导规则 + 物理出处 + 样本量 + 置信度, 让每个条目都答得出「凭什么在这儿」。"
  (let [p (:provenance definition)]
    (str/join " · "
              (remove str/blank?
                      [(when-let [r (:rule p)] (str "规则 " r))
                       (when-let [d (:datasource p)] (str "数据源 " d))
                       (when-let [l (get-in definition [:graph :node_label])] (str "Neo4j 标签 " l))
                       (when-let [t (:rel_type p)] (str "Neo4j 关系类型 " t))
                       (when-let [n (:node_count p)] (str "样本 " n " 个节点"))
                       (when-let [e (:edge_count p)] (str "样本 " e " 条边"))
                       (when-let [dc (:discovery p)]
                         (str "挖掘参数: " (:mode dc)
                              (when-let [l (:label dc)] (str ", label=" l))
                              (when-let [x (:node_id dc)] (str ", node=" x))
                              (when-let [f (:from_id dc)] (str ", path=" f "→" (:to_id dc)))
                              ", 本次 " (:nodes dc) " 节点/" (:edges dc) " 边"))
                       (when-let [c (:confidence p)] (str "置信度 " c))]))))

(defn- object-table [objects executing]
  (let [rows (map-indexed #(assoc %2 :key %1) objects)]
    [:> ui/Table
     {:size "small" :pagination #js {:pageSize 8} :dataSource (clj->js rows)
      :columns (clj->js
                [{:title "类型" :dataIndex "kind" :width 110
                  :render (fn [v] (ui/el [:> ui/Tag {:color (kind-colors v)} (kind-labels v v)]))}
                 {:title "业务名称" :dataIndex "label" :width 180}
                 {:title "编码" :dataIndex "ref" :render (fn [v] (ui/el [:code v]))}
                 {:title "来源" :key "origin" :width 130
                  :render (fn [_ row]
                            (let [d (get (js->clj row :keywordize-keys true) :definition)
                                  p (:provenance d)]
                              (ui/el (if-let [mode (:mode p)]
                                       [:span {:title (origin-tip d)}
                                        [:> ui/Tag {:color (get origin-colors mode "default")}
                                         (get origin-labels mode mode)]]
                                       [:> ui/Text {:type "secondary"} "人工定义"]))))}
                 {:title "状态" :dataIndex "status" :width 90
                  :render (fn [v] (ui/el [:> ui/Tag {:color (if (= v "draft") "gold" "default")} v]))}
                 {:title "版本" :dataIndex "revision" :width 70}
                 {:title "操作" :key "actions" :width 170
                  :render (fn [_ row] (let [x (js->clj row :keywordize-keys true)]
                                        (ui/el
                                         [:> ui/Space {:size 4}
                                          (when (and (= "action" (:kind x)) (get-in x [:definition :pipeline_id]))
                                            [:> ui/Button {:size "small" :onClick #(rf/dispatch [::execute-action (:ref x) true])} "试跑草稿"])
                                          (when (:active_pipeline_id x)
                                            [:> ui/Button {:size "small" :type "primary"
                                                           :loading (= executing (:ref x))
                                                           :onClick #(rf/dispatch [::execute-action (:ref x)])} "执行生效版"])
                                          [:> ui/Button {:size "small" :onClick #(open-edit! x)} "编辑"]]))) }])}]))

(defn page []
  (let [{:keys [loading? error objects candidates health pipelines bootstrapping? saving? executing action-result]} @(rf/subscribe [::state])]
    [:div.page
     [:> ui/Card
      {:title (ui/el [:> ui/Space
                      "动态业务本体"
                      [:> ui/Tooltip {:title "实体、关系、动作可动态演进，并保存物理血缘、推导规则与置信度。Schema 重扫会给出影响对象和演进提案；变更进入草稿，发布后才影响问数与图谱。"}
                       [:> ui/Button {:type "text" :size "small" :icon (ui/i :question) :aria-label "动态业务本体说明"}]]])
       :extra (ui/el
               [:> ui/Space
                [:> ui/Button {:icon (ui/i :graph) :onClick #(rf/dispatch [::ev/navigate :graph {}])} "图谱验证"]
                [:> ui/Button {:icon (ui/i :reload) :onClick #(rf/dispatch [::load])} "刷新"]
                [:> ui/Button {:type "primary" :icon (ui/i :bulb) :loading bootstrapping?
                               :disabled (zero? (get candidates :count 0))
                               :onClick #(rf/dispatch [::bootstrap])}
                 (str "生成候选 " (get candidates :count 0))]])}
      (cond
        loading? [:div.boot [:> ui/Spin {:size "large"}]]
        error [:> ui/TransientAlert {:type "error" :showIcon true :title error}]
        :else
        [:<>
         [:> ui/Row {:gutter #js [12 12] :class "ontology-summary" :style {:marginBottom 16}}
          [:> ui/Col {:xs 24 :sm 12 :xl 6} [:> ui/Card {:size "small"} [:> ui/Statistic {:title "业务实体" :value (:entities health)}]]]
          [:> ui/Col {:xs 24 :sm 12 :xl 6} [:> ui/Card {:size "small"} [:> ui/Statistic {:title "实体关系" :value (:relationships health)}]]]
          [:> ui/Col {:xs 24 :sm 12 :xl 6} [coverage-card "数据集覆盖" (:dataset_coverage health)]]
          [:> ui/Col {:xs 24 :sm 12 :xl 6} [coverage-card "维度覆盖" (:dimension_coverage health)]]]
         [ob/card]
         [:> ui/Flex {:gap 8 :style {:marginBottom 12}}
          [:> ui/Button {:icon (ui/i :plus) :onClick #(open-new! "entity")} "新建实体"]
          [:> ui/Button {:icon (ui/i :plus) :onClick #(open-new! "entity_relationship")} "新建关系"]
          [:> ui/Button {:icon (ui/i :plus) :onClick #(open-new! "action")} "新建动作"]
          (when (seq (:cross_source_relationships health))
            [:> ui/Tag {:color "cyan"} (str "跨源关系 " (count (:cross_source_relationships health)) " 条")])]
         (when action-result
           [:> ui/Alert {:type "success" :showIcon true :closable true :style {:marginBottom 12}
                         :title (str (if (= "workspace" (:source action-result)) "草稿试跑"
                                          (str "生效版 " (or (:version_label action-result) (:release_id action-result)))) " · " (get-in action-result [:result :row_count] 0) " 行")
                         :description (str "耗时 " (get-in action-result [:result :elapsed_ms] 0)
                                           " ms；执行记录已进入审计日志。")
                         :onClose #(rf/dispatch [::dismiss-action-result])}])
         [:> ui/Input {:aria-label "检索本体对象" :placeholder "按业务名称或对象编码检索" :allowClear true
                       :style {:maxWidth 420 :marginBottom 12} :value @object-search
                       :onChange #(reset! object-search (value %))}]
         [object-table (filter #(str/includes? (str/lower-case (str (:label %) " " (:ref %)))
                                               (str/lower-case (str/trim @object-search))) objects) executing]])]
     [editor-modal saving? pipelines]]))
