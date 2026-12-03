(ns hongchuang.askdata.views.trace
  "问答追溯抽屉 (管理视角): 回答、口径、SQL、理解过程、耗时与审计。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.trace :as t]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]))

(def status-badge {"succeeded" ["success" "成功"] "clarified" ["processing" "澄清"] "rejected" ["warning" "拒答"]
                   "failed" ["error" "失败"] "running" ["default" "进行中"]})

(defn- table [cols rows]
  [:> ui/Table {:size "small" :pagination false :rowKey "i" :scroll #js {:x true}
                :columns (clj->js (for [[i c] (map-indexed vector cols)] {:title c :dataIndex (str "c" i) :key (str "c" i)}))
                :dataSource (clj->js (map-indexed (fn [i row] (into {:i i} (map-indexed (fn [j v] [(str "c" j) (str v)]) row))) rows))}])

(defn- doc-sources [title sources]
  (when (seq sources)
    [:div.trace-sources
     [:> ui/Text {:type "secondary"} title]
     (for [{:keys [n title location content cited kind]} sources]
       ^{:key n}
       [:div.trace-source {:class (when cited "cited")}
        [:div [:span.src-no n] (when (= "semantic" kind) [:> ui/Tag {:color "blue"} "语义模型"]) [:b title]
         (when (and (seq location) (not= "semantic" kind)) [:span.src-loc (str " · " location)])
         (when cited [:> ui/Tag {:color "green" :class "src-tag"} "引用"])]
        [:div.src-content content]])]))

(defn- answer-tab [{:keys [answer_text clarify reject error result_preview row_count truncated feedback doc_answer intent]}]
  (let [doc? (= "doc_answer" intent)]
    [:div.trace-tab
     (when doc?
       [:> ui/Flex {:gap 6 :align "center" :wrap true}
        [:> ui/Tag {:color "green"} (if (= "extractive" (:mode doc_answer)) "按资料回答 (摘录)" "按资料回答")]
        (when (or reject clarify)
          [:> ui/Text {:type "secondary" :class "small"}
           (str "规划结果为" (if reject (str "拒答: " (:message reject)) "澄清") ", 资料中有答案, 改为按资料回答")])])
     (when answer_text [:> ui/Paragraph {} answer_text])
     (when (and clarify (not doc?))
       [:> ui/Alert {:type "info" :showIcon true :title (str "澄清: " (:question clarify))
                     :description (str/join " / " (map :label (:options clarify)))}])
     (when (and reject (not doc?)) [:> ui/Alert {:type "warning" :showIcon true :title (str "拒答: " (:message reject))}])
     (when doc_answer
       [doc-sources (if doc? "资料 (标 “引用” 的是回答依据)" "拒答时附上的相关资料") (:sources doc_answer)])
   (when error [:> ui/Alert {:type "error" :showIcon true :title (str "失败 (" (:stage error (:code error)) "): " (:message error))}])
   (when (seq (:rows result_preview))
     [:<>
      [:> ui/Text {:type "secondary"} (str "结果 " row_count " 行" (when truncated " (已截断)") ", 预览前 " (min 20 (count (:rows result_preview))) " 行")]
      [table (map #(or (:label %) (:name %)) (:columns result_preview)) (take 20 (:rows result_preview))]])
   (when feedback
     [:> ui/Alert {:type (if (= -1 (:rating feedback)) "error" "success") :showIcon true
                   :title (str (if (= -1 (:rating feedback)) "差评" "好评")
                               (when (seq (:reasons feedback)) (str ": " (str/join "、" (:reasons feedback))))
                               (when (:comment feedback) (str " · " (:comment feedback))))}])]))

(defn- scope-tab [{:keys [plan labels approved release as_of]}]
  (let [l #(get labels (keyword %) (get labels % %))
        {:keys [metrics dimensions filters time detail]} plan]
    [:> ui/Descriptions
     {:size "small" :column 1 :bordered true :styles #js {:label #js {:width 96}}
      :items (clj->js
              (remove nil?
                      [{:key "i" :label "意图" :children (or (:intent plan) "—")}
                       (when (seq metrics) {:key "m" :label "指标" :children (str/join "、" (map (comp l :ref) metrics))})
                       (when (seq dimensions) {:key "d" :label "分组" :children (str/join "、" (map (comp l :ref) dimensions))})
                       (when detail {:key "e" :label "明细" :children (str/join "、" (map l (:fields detail)))})
                       {:key "f" :label "用户过滤" :children (or (not-empty (str/join "; " (for [f filters] (str (l (:ref f)) " " (:op f) " " (str/join "、" (:values f)))))) "无")}
                       {:key "t" :label "时间" :children (if (:range time) (js/JSON.stringify (clj->js (:range time))) "不限")}
                       {:key "s" :label "系统过滤" :children (or (not-empty (str/join "; " (for [f (:injected_filters approved)] (str (l (:ref f)) " ∈ " (str/join "、" (:values f)))))) "无")}
                       (when (seq (:column_masks approved)) {:key "k" :label "脱敏" :children (str/join "、" (map (comp l :ref) (:column_masks approved)))})
                       {:key "r" :label "语义版本" :children (str (or (:version_label release) (str "#" (:id release))) " · 基准日 " as_of)}]))}]))

(defn- sql-tab [{:keys [sql_text sql_params]}]
  (if sql_text
    [:div.trace-tab
     [:pre.sql sql_text]
     (when (seq sql_params) [table ["参数" "值"] (for [[k v] (sort-by (comp str key) sql_params)] [(str ":" (name k)) v])])]
    [:> ui/Blank {:description "没有执行 SQL, 或没有查看 SQL 的权限"}]))

(defn- process-tab [{:keys [evidence llm_calls timings]}]
  [:div.trace-tab
   [:h4 "理解过程"]
   (if (seq evidence)
     [table ["原文片段" "链接对象" "途径"] (for [e evidence] [(:span e) (:target e) (:via e)])]
     [:> ui/Text {:type "secondary"} "无"])
   [:h4 "大模型调用"]
   (if (seq llm_calls)
     [table ["节点" "模型" "提示词版本" "输入 token" "输出 token" "耗时 ms"]
      (for [c llm_calls] [(:node c) (:model c) (:prompt_version c) (:in_tokens c) (:out_tokens c) (:ms c)])]
     [:> ui/Text {:type "secondary"} "没有调用大模型 (规则完成)"])
   [:h4 "耗时"]
   [table ["阶段" "毫秒"] (for [[k v] (sort-by val > timings)] [(name k) v])]])

(defn- audit-tab [{:keys [audit]}]
  [:> ui/Timeline {:items (clj->js (for [a (reverse audit)]
                                     {:key (:id a)
                                      :content (ui/el [:div.tl-item [:b (t/action-name (:action a))] " "
                                                        [:> ui/Text {:type "secondary"} (str (fmt/datetime (:at a)) " · " (or (:actor a) "系统"))]
                                                        (when (seq (:detail a)) [:div.mono-sm (js/JSON.stringify (clj->js (:detail a)))])])}))}])

(defn trace-drawer []
  (let [{:keys [open? id loading? data error tab]} @(rf/subscribe [::t/state])
        [b label] (status-badge (:status data) ["default" (:status data)])]
    [:> ui/Drawer {:open (boolean open?) :size 720 :destroyOnHidden true :onClose #(rf/dispatch [::t/close])
                   :title "问答追溯" :extra (ui/el [:code id])}
     (cond
       loading? [:div.diff-loading [:> ui/Spin]]
       error [:> ui/TransientAlert {:type "error" :showIcon true :title error}]
       data
       [:div.trace
        [:div.trace-head
         [:b.trace-q (:question data)]
         [:> ui/Space {:size 12 :wrap true}
          [:> ui/Badge {:status b :text label}]
          [:span (get-in data [:user :display_name])]
          [:> ui/Text {:type "secondary"} (fmt/datetime (:created_at data))]]]
        [:> ui/Tabs {:activeKey (or tab "answer") :onChange #(rf/dispatch [::t/tab %])
                     :items (clj->js [{:key "answer" :label "回答" :children (ui/el [answer-tab data])}
                                      {:key "scope" :label "口径" :children (ui/el [scope-tab data])}
                                      {:key "sql" :label "SQL" :children (ui/el [sql-tab data])}
                                      {:key "process" :label "理解过程与耗时" :children (ui/el [process-tab data])}
                                      {:key "audit" :label (str "审计 (" (count (:audit data)) ")") :children (ui/el [audit-tab data])}])}]])]))
