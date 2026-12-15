(ns hongchuang.askdata.views.evaluation
  "评测 (06 §3.8): 评测运行 (列表 + 详情: 通过率、按检查项/标签的失败分布、逐题检查与实际输出) 与 用例管理 (导入、启停)。
  每个用例都按真实问数链路运行, 结果与黄金 SQL 比对, 用来在发布前后确认口径与理解没有退步。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.evaluation :as e]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.model.subs :as ms]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(def status-view {"running" ["processing" "运行中"] "passed" ["success" "全部通过"] "failed" ["error" "有失败"] "error" ["error" "出错"]})

(defn- status-badge [s] (let [[b t] (status-view s ["default" s])] [:> ui/Badge {:status b :text t}]))

(defn- planner-tag [{:keys [llm vectors]}]
  [:> ui/Tooltip {:title (str (if llm (str "规划: 规则 + 大模型 " llm " (混合模式)") "规划: 仅规则") (when vectors " · 向量召回开启"))}
   [:> ui/Tag {:color (if llm "purple" "default")} (if llm (str "大模型 " llm) "规则规划")]])

(defn- pct [a b] (if (pos? b) (str (js/Math.round (* 100 (/ a b))) "%") "—"))

;; ---------------------------------------------------------------- 运行详情
(defn- check-tags [checks]
  [:span.check-tags
   (for [{:keys [name ok message]} checks]
     ^{:key name}
     [:> ui/Tooltip {:title (when-not ok message)}
      [:> ui/Tag {:color (if ok "success" "error")} (str (if ok "✓ " "✗ ") (e/check-names name name))]])])

(defn- plan-summary [{:keys [metrics dimensions filters time]}]
  (str/join " · " (remove str/blank?
                          [(str/join "、" (map :ref metrics))
                           (when (seq dimensions) (str "按 " (str/join "、" (map :ref dimensions))))
                           (when (seq filters) (str/join "; " (for [f filters] (str (:ref f) " " (:op f) " " (str/join "、" (:values f))))))
                           (when-let [rg (:range time)] (str "时间 " (js/JSON.stringify (clj->js rg))))])))

(defn- result-detail [{:keys [checks actual run_id]}]
  [:div.eval-detail
   (when run_id
     [:div [:> ui/Button {:size "small" :icon (ui/i :code) :onClick #(rf/dispatch [:hongchuang.askdata.trace/open run_id])}
            "查看问答追溯"]])
   (for [{:keys [name message detail]} (remove :ok checks)]
     ^{:key name}
     [:> ui/Alert {:type "error" :showIcon true :title (str (e/check-names name name) ": " message)
                   :description (when detail
                                  (ui/el [:div.mono-sm
                                          [:div (str "期望前 5 行: " (js/JSON.stringify (clj->js (:expected_head detail))))]
                                          [:div (str "实际前 5 行: " (js/JSON.stringify (clj->js (:actual_head detail))))]]))}])
   (when actual
     [:> ui/Descriptions {:size "small" :column 1 :bordered true
                          :items (clj->js (remove nil?
                                                  [{:key "i" :label "实际意图" :children (str (:intent actual) " (" (:status actual) ")")}
                                                   (when (seq (get-in actual [:plan :metrics]))
                                                     {:key "p" :label "计划" :children (plan-summary (:plan actual))})
                                                   (when-let [c (:clarify actual)]
                                                     {:key "c" :label "澄清" :children (str (:question c) " → " (str/join " / " (map :label (:options c))))})
                                                   (when-let [rj (:reject actual)]
                                                     {:key "r" :label "拒答" :children (str (:reason rj) ": " (:message rj))})
                                                   (when-let [inj (seq (get-in actual [:approved :injected_filters]))]
                                                     {:key "j" :label "行级注入" :children (plan-summary {:filters inj})})
                                                   (when (:sql actual)
                                                     {:key "s" :label "SQL" :children (ui/el [:pre.sql (:sql actual)])})
                                                   (when (seq (:head actual))
                                                     {:key "h" :label (str "结果 (共 " (:rows actual) " 行)")
                                                      :children (ui/el [:span.mono-sm (str (str/join ", " (:columns actual)) "\n"
                                                                                           (str/join "\n" (map #(js/JSON.stringify (clj->js %)) (:head actual))))])})
                                                   (when (:answer actual) {:key "a" :label "回答" :children (:answer actual)})
                                                   (when-let [er (:error actual)] {:key "e" :label "错误" :children (:message er)})]))}])])

(defn run-detail []
  (let [{:keys [run expanded result-filter]} @(rf/subscribe [::e/state])
        {:keys [summary results status]} run
        {:keys [total done passed failed by_check by_tag]} summary
        running? (= "running" status)
        shown (if (= "failed" result-filter) (remove :passed results) results)
        by-code (into {} (map (juxt :code identity)) results)
        rec #(get by-code (gobj/get % "code"))]
    (when run
      [:> ui/Card {:class "eval-run"
                   :title (ui/el [:> ui/Space {}
                                  [:span (str "评测 #" (:id run))]
                                  [status-badge status]
                                  [planner-tag summary]
                                  [:> ui/Tag {:icon (ui/i :release)} (str "版本 " (:version_label run))]])
                   :extra (ui/el [:> ui/Text {:type "secondary"}
                                  (str (:started_by_name run) " · " (fmt/datetime (:started_at run)) (when (:notes run) (str " · " (:notes run))))])}
       [:> ui/Row {:gutter 24 :align "middle" :class "eval-stats"}
        [:> ui/Col {:span 6}
         [:> ui/Statistic {:title "通过" :value (str (or passed 0) " / " (or total 0)) :suffix (pct passed total)}]]
        [:> ui/Col {:span 18}
         (if running?
           [:div [:> ui/Text {:type "secondary"} (str "运行中 " done " / " total)]
            [:> ui/Progress {:percent (js/Math.round (* 100 (/ (or done 0) (max 1 total)))) :status "active"}]]
           (let [bad-tags (for [[t {:keys [passed total]}] (sort-by key by_tag) :when (< passed total)] [t passed total])]
             [:div.eval-breakdown
              [:div
               [:> ui/Text {:type "secondary"} "检查项: "]
               (if (seq by_check)
                 (for [[k n] by_check] ^{:key k} [:> ui/Tag {:color "error"} (str (e/check-names (name k) (name k)) " 失败 " n)])
                 [:> ui/Text {} "全部通过"])]
              [:div
               [:> ui/Text {:type "secondary"} "标签: "]
               (if (seq bad-tags)
                 (for [[t p n] bad-tags] ^{:key t} [:> ui/Tag {:color "orange"} (str (name t) " " p "/" n)])
                 [:> ui/Tooltip {:title (str/join "、" (map (comp name key) (sort-by key by_tag)))}
                  [:> ui/Text {} (str (count by_tag) " 个标签全部通过")]])]]))]]
       [:> ui/Flex {:justify "space-between" :align "center" :class "toolbar"}
        [:> ui/Segmented {:value (or result-filter "all") :onChange #(rf/dispatch [::e/result-filter %])
                          :options (clj->js [{:value "all" :label (str "全部 " (count results))}
                                             {:value "failed" :label (str "未通过 " (or failed 0))}])}]
        (when (and (not running?) (pos? (or failed 0)))
          [:> ui/Button {:icon (ui/i :reload)
                         :onClick #(rf/dispatch [::e/open-start {:scope "codes" :codes (mapv :code (remove :passed results))
                                                                 :notes (str "重跑 #" (:id run) " 的失败用例")}])}
           "重跑失败的用例"])]
       [:> ui/Table
        {:rowKey "code" :size "small" :pagination #js {:pageSize 20 :hideOnSinglePage true :size "small"}
         :dataSource (clj->js (map #(select-keys % [:code]) shown))
         :expandable #js {:expandedRowKeys (clj->js expanded)
                          :onExpandedRowsChange (fn [ks] (rf/dispatch [::e/expand (js->clj ks)]))
                          :expandedRowRender (fn [r] (ui/el [result-detail (rec r)]))}
         :columns
         (clj->js
          [{:title "用例" :key "code" :width 70 :render (fn [_ r] (ui/el [:> ui/Tag {} (gobj/get r "code")]))}
           {:title "问题" :key "q"
            :render (fn [_ r] (let [x (rec r)]
                                (ui/el [:div.table-cell [:span (:question x)]
                                        [:span.cell-sub (str (:title x) " · " (:as_user x))]])))}
           {:title "结果" :key "passed" :width 90
            :render (fn [_ r] (ui/el (if (:passed (rec r))
                                       [:> ui/Badge {:status "success" :text "通过"}]
                                       [:> ui/Badge {:status "error" :text "未通过"}])))}
           {:title "检查" :key "checks" :render (fn [_ r] (ui/el [check-tags (:checks (rec r))]))}
           {:title "耗时" :key "ms" :width 80 :align "right" :render (fn [_ r] (str (:duration_ms (rec r)) " ms"))}])}]])))

(defn runs-tab []
  (let [{:keys [runs run-id loading?]} @(rf/subscribe [::e/state])
        by-id (into {} (map (juxt :id identity)) runs)
        rec #(get by-id (gobj/get % "id"))]
    [:> ui/Row {:gutter 16 :align "top"}
     [:> ui/Col {:xs 24 :xl 7}
      [:> ui/Card {:size "small" :title "评测运行"}
       [:> ui/Table
        {:rowKey "id" :size "small" :loading (boolean loading?) :showHeader false
         :pagination {:pageSize 12 :hideOnSinglePage true :size "small"}
         :rowClassName (fn [r] (if (= run-id (gobj/get r "id")) "row-active" ""))
         :onRow (fn [r] #js {:onClick #(rf/dispatch [::e/open-run (gobj/get r "id")]) :style #js {:cursor "pointer"}})
         :dataSource (clj->js (map #(select-keys % [:id]) runs))
         :locale #js {:emptyText (ui/el [:> ui/Blank {:description "还没有评测运行"}])}
         :columns (clj->js
                   [{:key "r"
                     :render (fn [_ r] (let [{:keys [id status summary version_label started_at]} (rec r)]
                                         (ui/el [:div.table-cell
                                                 [:span [:b (str "#" id)] " " [status-badge status]]
                                                 [:span.cell-sub (str "版本 " version_label " · " (fmt/datetime started_at))]])))}
                    {:key "p" :width 70 :align "right"
                     :render (fn [_ r] (let [{:keys [passed total]} (:summary (rec r))] (str passed "/" total)))}])}]]]
     [:> ui/Col {:xs 24 :xl 17}
      (if run-id [run-detail] [:> ui/Card {} [:> ui/Blank {:description "选择左侧的评测运行, 或点右上角 “运行评测”"}]])]]))

;; ---------------------------------------------------------------- 用例
(defn cases-tab []
  (let [{:keys [cases]} @(rf/subscribe [::e/state])
        by-id (into {} (map (juxt :id identity)) cases)
        rec #(get by-id (gobj/get % "id"))]
    [:> ui/Card {:size "small"
                 :title (ui/el [:span "验收用例 " [:> ui/Text {:type "secondary"} (str (count cases) " 个, 启用 " (count (filter :enabled cases)))]])
                 :extra (ui/el [:> ui/Space {}
                                [:> ui/Button {:onClick #(rf/dispatch [::e/import true])} "导入 Demo 验收集"]
                                [:> ui/Button {:icon (ui/i :upload) :onClick #(rf/dispatch [::e/open-import])} "导入 YAML"]])}
     [:> ui/Table
      {:rowKey "id" :size "small" :pagination {:pageSize 30 :hideOnSinglePage true}
       :dataSource (clj->js (map #(select-keys % [:id]) cases))
       :locale #js {:emptyText (ui/el [:> ui/Blank {:description "还没有用例, 先导入 Demo 验收集或自己的 YAML"}])}
       :columns
       (clj->js
        [{:title "用例" :key "code" :width 70 :render (fn [_ r] (ui/el [:> ui/Tag {} (:code (rec r))]))}
         {:title "问题" :key "q"
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el [:div.table-cell [:span (:question x)]
                                      [:span.cell-sub (str (:title x) (when (seq (:history x)) (str " · 前序: " (str/join " / " (:history x)))))]])))}
         {:title "期望" :key "intent" :width 110 :render (fn [_ r] (:expected_intent (rec r)))}
         {:title "提问人" :key "user" :width 90 :render (fn [_ r] (:as_user (rec r)))}
         {:title "标签" :key "tags" :width 200
          :render (fn [_ r] (ui/el [:span (for [t (:tags (rec r))] ^{:key t} [:> ui/Tag {} t])]))}
         {:title "黄金 SQL" :key "g" :width 80 :render (fn [_ r] (if (:golden_sql (rec r)) "有" "—"))}
         {:title "最近结果" :key "last" :width 90
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el (case (:last_passed x)
                                       true [:> ui/Badge {:status "success" :text "通过"}]
                                       false [:> ui/Badge {:status "error" :text "未通过"}]
                                       [:> ui/Text {:type "secondary"} "—"]))))}
         {:title "启用" :key "enabled" :width 110
          :render (fn [_ r] (let [x (rec r)]
                              (ui/el [:> ui/Space {:size 4}
                                      [:> ui/Switch {:size "small" :checked (boolean (:enabled x)) :aria-label (str "启用 " (:code x))
                                                     :onChange #(rf/dispatch [::e/toggle-case (:id x) %])}]
                                      [:> ui/Popconfirm {:title (str "删除用例 " (:code x) "?") :description "它的历史评测结果一并删除。"
                                                         :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                                                         :onConfirm #(rf/dispatch [::e/delete-case (:id x)])}
                                       [:> ui/Button {:size "small" :type "text" :danger true :icon (ui/i :delete)
                                                      :aria-label (str "删除用例 " (:code x))}]]])))}])}]]))

;; ---------------------------------------------------------------- 对话框
(defn start-modal []
  (let [{:keys [start cases]} @(rf/subscribe [::e/state])
        {:keys [open? scope tags codes notes release-id busy?]} start
        releases @(rf/subscribe [::ms/releases])
        all-tags @(rf/subscribe [::e/all-tags])
        enabled (filter :enabled cases)
        n (case scope
            "tags" (count (filter #(some (set tags) (:tags %)) enabled))
            "codes" (count codes)
            "failed" (count (filter #(false? (:last_passed %)) enabled))
            (count enabled))]
    (when open?
      [:> ui/Modal {:open true :title "运行评测" :width 560 :destroyOnHidden true :okText (str "运行 " n " 个用例") :cancelText "取消"
                    :styles #js {:body #js {:maxHeight "calc(100vh - 220px)" :overflowY "auto"}}
                    :okButtonProps #js {:disabled (zero? n)} :confirmLoading (boolean busy?)
                    :onOk #(rf/dispatch [::e/start]) :onCancel #(rf/dispatch [::e/close-start])}
       [:> ui/Form {:layout "vertical"}
        [:> ui/FormItem {:label "语义模型版本" :htmlFor "eval-release" :extra "默认用当前生效版本; 也可以选历史版本做对比"}
         [:> ui/Select {:id "eval-release" :allowClear true :placeholder "当前生效版本" :value release-id
                        :options (clj->js (for [rl releases] {:value (:id rl) :label (str (:version_label rl) (when (:active rl) " (生效)"))}))
                        :onChange #(sync! [::e/edit-start :release-id %])}]]
        [:> ui/FormItem {:label "用例范围"}
         [:> ui/RadioGroup {:value scope :onChange #(sync! [::e/edit-start :scope (.. % -target -value)])
                            :options (clj->js [{:value "all" :label "全部启用的"} {:value "tags" :label "按标签"}
                                               {:value "failed" :label "上次未通过的"} {:value "codes" :label "指定用例"}])}]]
        (when (= scope "tags")
          [:> ui/FormItem {:label "标签" :htmlFor "eval-tags"}
           [:> ui/Select {:id "eval-tags" :mode "multiple" :maxTagCount "responsive" :value (clj->js tags) :options (clj->js (for [t all-tags] {:value t :label t}))
                          :onChange #(sync! [::e/edit-start :tags (js->clj %)])}]])
        (when (= scope "codes")
          [:> ui/FormItem {:label "用例" :htmlFor "eval-codes"}
           [:> ui/Select {:id "eval-codes" :mode "multiple" :maxTagCount "responsive"
                          :maxTagPlaceholder (fn [omitted] (str "+" (count omitted) " 个用例"))
                          :value (clj->js codes) :optionFilterProp "label"
                          :options (clj->js (for [c enabled] {:value (:code c) :label (str (:code c) " " (:question c))}))
                          :onChange #(sync! [::e/edit-start :codes (js->clj %)])}]])
        [:> ui/FormItem {:label "说明" :htmlFor "eval-notes"}
         [:> ui/Input {:id "eval-notes" :value notes :placeholder "如: 发布前回归" :onChange #(sync! [::e/edit-start :notes (.. % -target -value)])}]]
        [:> ui/Alert {:type "info" :showIcon true
                      :title "每个用例按真实问数链路运行 (以用例里的提问人身份), 会产生问数记录与审计日志; 结果与黄金 SQL 比对。"}]]])))

(defn import-modal []
  (let [{:keys [open? yaml busy?]} (:import @(rf/subscribe [::e/state]))]
    (when open?
      [:> ui/Modal {:open true :title "导入用例 (YAML)" :width 720 :destroyOnHidden true :okText "导入" :cancelText "取消"
                    :okButtonProps #js {:disabled (str/blank? yaml)} :confirmLoading (boolean busy?)
                    :onOk #(rf/dispatch [::e/import false]) :onCancel #(rf/dispatch [::e/close-import])}
       [:> ui/Paragraph {:type "secondary"} "格式同 demo/acceptance.yaml: cases / guards 列表, 每个用例有 code、question、expect, 可选 as_user、history、golden。按 code 新增或更新。"]
       [:> ui/Flex {:gap 8 :class "toolbar"}
        [:label.ant-btn.ant-btn-default.file-btn (ui/i :upload) " 选择 YAML 文件"
         [:input {:type "file" :accept ".yaml,.yml" :aria-label "选择 YAML 文件"
                  :on-change (fn [ev] (when-let [f (aget (.. ev -target -files) 0)]
                                        (-> (.text f) (.then #(rf/dispatch [::e/import-yaml %])))))}]]]
       [:> ui/TextArea {:aria-label "YAML 内容" :rows 12 :class "mono" :value yaml
                        :onChange #(sync! [::e/import-yaml (.. % -target -value)])}]])))

;; ---------------------------------------------------------------- 页面
(defn eval-page []
  (let [{:keys [tab error]} @(rf/subscribe [::e/state])
        running? (some #(= "running" (:status %)) (:runs @(rf/subscribe [::e/state])))]
    [:div.page
     (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "page-alert"}])
     [:> ui/Tabs {:activeKey (or tab "runs") :onChange #(rf/dispatch [::e/set-tab %])
                  :tabBarExtraContent (ui/el [:> ui/Button {:type "primary" :icon (ui/i :play) :disabled (boolean running?)
                                                            :onClick #(rf/dispatch [::e/open-start {}])}
                                              (if running? "评测运行中…" "运行评测")])
                  :items (clj->js [{:key "runs" :label "评测运行" :children (ui/el [runs-tab])}
                                   {:key "cases" :label "用例" :children (ui/el [cases-tab])}])}]
     [start-modal]
     [import-modal]]))
