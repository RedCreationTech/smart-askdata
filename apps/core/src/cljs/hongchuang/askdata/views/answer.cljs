(ns hongchuang.askdata.views.answer
  "答案卡片 (06 §3.1): 结论先行, 口径随行, 可改口径, 可追溯。antd 版本。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.run :as run]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.chart :as chart]
   [re-frame.core :as rf]))

(def stages [[:understanding "理解问题"] [:planned "生成查询计划并完成权限审批"] [:querying "查询数据"] [:analyzing "分析并生成结论"]])
(def stage-rank {:understanding 0 :approving 1 :planned 1 :querying 2 :result 3 :analyzing 3 :answering 4 :done 4})

(defn- progress [status message]
  (let [cur (stage-rank status 0)]
    [:> ui/Steps {:orientation "vertical" :size "small" :current cur :aria-label "进度"
                  :items (clj->js (for [[i [_ label]] (map-indexed vector stages)]
                                    (cond-> {:title label}
                                      (= i cur) (assoc :content (or message "") :icon (ui/el [:> ui/Spin {:size "small"}])))))}]))

;; ---------------------------------------------------------------- 口径标签
(def time-options
  [["本月至今" {:type "to_date" :unit "month"}]
   ["上个月" {:type "relative" :unit "month" :offset -1 :count 1}]
   ["本季度至今" {:type "to_date" :unit "quarter"}]
   ["上季度" {:type "relative" :unit "quarter" :offset -1 :count 1}]
   ["今年以来" {:type "to_date" :unit "year"}]
   ["去年" {:type "relative" :unit "year" :offset -1 :count 1}]])

(def compare-names {"yoy" "同比" "mom" "环比" "pop" "较上期" "share" "占比"})

(defn- without [xs i] (let [v (vec xs)] (vec (concat (subvec v 0 i) (subvec v (inc i))))))

(defn- scope-tags [{:keys [id plan labels definitions result assumptions injected-summary status]}]
  (let [label #(get labels (keyword %) (get labels % %))
        running? (not (#{:done :rejected :error :clarify} status))
        closable (fn [on-close] {:closable (not running?)
                                 :onClose (fn [e] (.preventDefault e) (on-close))})]
    [:div.scope
     (for [{r :ref} (:metrics plan)]
       ^{:key r}
       [:> ui/Tooltip {:title (or (get definitions (keyword r)) (get definitions r))}
        [:> ui/Tag {:color "blue" :class "tag metric"} "指标 · " (label r)]])
     (when-let [w (get-in result [:windows :cur])]
       [:> ui/Select {:size "small" :value (fmt/window-label w) :disabled running? :aria-label "时间范围"
                      :popupMatchSelectWidth false :style {:minWidth 150}
                      :options (clj->js (for [[i [txt _]] (map-indexed vector time-options)] {:value i :label txt}))
                      :onChange (fn [v] (rf/dispatch [::ev/rerun id {:time (assoc (:time plan) :range (second (nth time-options v)))}]))}])
     (for [{r :ref} (:dimensions plan)]
       ^{:key r} [:> ui/Tag {} "按 " (label r)])
     (for [[i f] (map-indexed vector (:filters plan))]
       ^{:key (str "f" i)}
       [:> ui/Tooltip {:title "移除这个条件后重新查询"}
        [:> ui/Tag (closable #(rf/dispatch [::ev/rerun id {:filters (without (:filters plan) i)}]))
         (label (:ref f)) " = " (str/join "、" (:values f))]])
     (for [c (:compare plan)]
       ^{:key (:type c)}
       [:> ui/Tag (closable #(rf/dispatch [::ev/rerun id {:compare (vec (remove #{c} (:compare plan)))}]))
        (compare-names (:type c))])
     (when injected-summary
       [:> ui/Tooltip {:title "按你的数据权限自动附加, 不可移除"}
        [:> ui/Tag {:color "gold" :icon (ui/i :lock)} injected-summary]])
     (for [[i a] (map-indexed vector assumptions)]
       ^{:key (str "a" i)}
       [:> ui/Tooltip {:title "系统默认假设, 可在追问中修改"}
        [:> ui/Tag {:class "tag-assumed"} (:text a)]])]))

;; ---------------------------------------------------------------- 各状态卡片
(defn- followups [xs]
  (when (seq xs)
    [:div.followups
     [:> ui/Text {:type "secondary"} "继续问："]
     (for [x xs] ^{:key x} [:> ui/Button {:size "small" :shape "round" :onClick #(rf/dispatch [::ev/ask x])} x])]))

(defn- clarify-card [{:keys [id clarify]}]
  [:> ui/Card {:class "answer-card"}
   [:> ui/Flex {:gap 10 :align "flex-start"}
    [:span.card-icon (ui/i :question)]
    [:div.grow
     [:p.conclusion (:question clarify)]
     [:div.options
      (for [[i o] (map-indexed vector (:options clarify))]
        ^{:key i}
        [:button.option {:on-click #(rf/dispatch [::ev/rerun id (:patch o)])}
         [:span.option-label (:label o)]
         (when (:description o) [:span.option-desc (:description o)])])]
     [:> ui/Text {:type "secondary"} "选择后直接执行已确定的部分, 不会重新调用模型。"]]]])

;; ---------------------------------------------------------------- 按资料回答 (01 §7)
(defn- cited-text [text]
  (into [:<>] (map-indexed (fn [i p] (if (vector? p)
                                       ^{:key i} [:sup.cite {:title (str "出处 " (second p))} (second p)]
                                       ^{:key i} [:span p]))
                           (run/cite-parts text))))

(defn- source-items [sources]
  (clj->js
   (for [{:keys [n title location content kind]} sources]
     {:key (str n)
      :label (ui/el [:span.src-label [:span.src-no n]
                     (when (= "semantic" kind) [:> ui/Tag {:color "blue" :class "src-tag"} "语义模型"])
                     title (when (and (seq location) (not= "semantic" kind)) [:span.src-loc (str " · " location)])])
      :children (ui/el [:div.src-content content])})))

(defn- sources-block [title sources]
  (when (seq sources)
    [:div.doc-sources
     [:> ui/Text {:type "secondary" :class "small"} title]
     [:> ui/Collapse {:size "small" :ghost true :items (source-items sources)}]]))

(defn- doc-answer [{:keys [text sources mode]}]
  (let [cited (filter :cited sources)]
    [:div.doc-answer
     [:> ui/Flex {:gap 6 :align "center" :class "doc-badge"}
      [:> ui/Tag {:color "green" :icon (ui/i :book)} "依据资料回答"]
      [:> ui/Text {:type "secondary" :class "small"}
       (if (= "extractive" mode) "摘自资料原文, 不是数据查询结果" "根据资料整理, 不是数据查询结果; 以原文为准")]]
     [:p.conclusion {:style {:white-space "pre-line"}} [cited-text text]]
     [sources-block "出处" (if (seq cited) cited sources)]]))

(defn- rejected-card [{:keys [answer]}]
  (let [policy? (= "policy_denied" (get-in answer [:reject :reason]))]
    [:> ui/Alert {:class "answer-card" :type (if policy? "warning" "info") :showIcon true
                  :icon (when policy? (ui/i :lock))
                  :title (:text answer)
                  :description (when (or (seq (:followups answer)) (seq (:related answer)))
                                 (ui/el [:<>
                                         [followups (:followups answer)]
                                         [sources-block "资料中的相关内容" (:related answer)]]))}]))

(defn- error-card [{:keys [error]}]
  [:> ui/Alert {:class "answer-card" :type "error" :showIcon true :title "这次没能完成查询"
                :description (str (:message error) " (" (:code error) ")")}])

(defn- duration [t] (if (< t 1000) (str t " ms") (str (/ (js/Math.round (/ t 100)) 10) " s")))

(defn answer-card [id]
  (let [run @(rf/subscribe [::subs/run id])
        view @(rf/subscribe [::subs/view id])
        {:keys [status question answer result chart]} run]
    [:div.turn
     [:div.question question]
     (case status
       :clarify [clarify-card run]
       :rejected [rejected-card run]
       :error [error-card run]
       [:> ui/Card {:class "answer-card card"}
        (cond
          (:doc answer) [doc-answer (:doc answer)]
          (:text answer) [:p.conclusion {:style {:white-space "pre-line"}} (:text answer)]
          (= status :reading) [:> ui/Flex {:gap 10 :align "center" :class "reading"}
                               [:> ui/Spin {:size "small"}] [:> ui/Text {:type "secondary"} (:stage-message run)]]
          :else [progress status (:stage-message run)])
        (when (:plan run) [scope-tags run])
        (when (seq (:rows result))
          (let [opt (when chart (chart/option chart result))
                chartable? (boolean (and chart (or (= "kpi" (:chart_type chart)) opt)))]
            [:div.answer-body
             (when chartable?
               [:> ui/Flex {:justify "flex-end"}
                [:> ui/Segmented {:size "small" :value (name view) :aria-label "展示方式"
                                  :options (clj->js [{:label "图表" :value "chart"} {:label "表格" :value "table"}])
                                  :onChange #(rf/dispatch [::ev/set-view id (keyword %)])}]])
             (cond
               (not chartable?) [chart/table result]
               (= view :table) [chart/table result]
               (= "kpi" (:chart_type chart)) [chart/kpi chart result]
               :else [chart/echart opt])]))
        (when (and (:text answer) (= status :done))
          [:<>
           [followups (:followups answer)]
           [:> ui/Flex {:class "card-foot" :align "center" :gap 4}
            [:> ui/Tooltip {:title "有帮助"}
             [:> ui/Button {:type "text" :aria-label "有帮助" :icon (ui/i (if (= 1 (:feedback run)) :like-on :like))
                            :onClick #(rf/dispatch [::ev/feedback id 1])}]]
            [:> ui/Tooltip {:title "没帮助"}
             [:> ui/Button {:type "text" :aria-label "没帮助" :icon (ui/i (if (= -1 (:feedback run)) :dislike-on :dislike))
                            :onClick #(rf/dispatch [::ev/feedback id -1])}]]
            [:span.grow]
            (when-let [t (get-in run [:timings :total_ms])] [:> ui/Text {:type "secondary"} (duration t)])
            (when-not (:doc answer)
              [:> ui/Button {:icon (ui/i :code) :onClick #(rf/dispatch [::ev/open-drawer id :scope])} "查看 SQL 与来源"])]])])]))
