(ns hongchuang.askdata.views.ask
  "问数工作台 (06 §3.1): 会话列表 + 对话流 + 输入框 + 口径与来源抽屉。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.answer :as answer]
   [hongchuang.askdata.voice :as voice]
   [re-frame.core :as rf]
   [reagent.core :as r]))

;; ---------------------------------------------------------------- 会话列表
(defn conversations []
  (let [convs @(rf/subscribe [::subs/conversations])
        active @(rf/subscribe [::subs/active-conv])]
    [:aside.conv-panel {:aria-label "对话"}
     [:> ui/Button {:type "primary" :ghost true :block true :icon (ui/i :plus)
                    :onClick #(rf/dispatch [::ev/new-conversation])} "新对话"]
     [:div.conv-title "最近对话"]
     (if (empty? convs)
       [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "还没有对话"}]
       [:nav.conv-list
        (for [c convs]
          ^{:key (:id c)}
          [:button.conv {:class (when (= (:id c) active) "on") :title (:title c)
                         :on-click #(rf/dispatch [::ev/select-conversation (:id c)])}
           (ui/i :chat) [:span (or (:title c) "未命名对话")]])])]))

;; ---------------------------------------------------------------- 口径与来源抽屉
(defn- scope-items [{:keys [plan labels definitions result injected-summary assumptions] :as run}]
  (let [label #(get labels (keyword %) (get labels % %))
        item (fn [k l children] {:key k :label l :children (ui/el children)})]
    [(item "m" "指标" [:div (for [{r :ref} (:metrics plan)]
                             ^{:key r} [:div.def [:b (label r)] " " [:code r]
                                        [:div [:> ui/Text {:type "secondary"} (or (get definitions (keyword r)) (get definitions r))]]])])
     (item "t" "时间" [:div (or (some-> (get-in result [:windows :cur]) fmt/window-label) "不限")
                      (when-let [p (get-in result [:windows :prev])] [:div [:> ui/Text {:type "secondary"} "对比期 " (fmt/window-label p)]])])
     (item "d" "分组" [:span (or (seq (str/join "、" (map (comp label :ref) (:dimensions plan)))) "无")])
     (item "f" "用户过滤" [:div (or (seq (for [f (:filters plan)] ^{:key (:ref f)} [:div (label (:ref f)) " " (:op f) " " (str/join "、" (:values f))])) "无")])
     (item "s" "系统过滤" [:span (or injected-summary "无")])
     (item "a" "默认假设" [:div (or (seq (for [a assumptions] ^{:key (:text a)} [:div (:text a)])) "无")])
     (item "r" "语义版本" [:span "release #" (:release-id run) " · 基准日 " (:as-of run)])]))

(defn drawer []
  (let [{:keys [open? run-id tab]} @(rf/subscribe [::subs/drawer])
        run @(rf/subscribe [::subs/run run-id])
        can-sql? @(rf/subscribe [::subs/can? "sql.view"])
        {:keys [evidence sql timings]} run]
    [:> ui/Drawer {:open (boolean (and open? run)) :size 580 :title "口径与来源"
                   :extra (ui/el [:code (:id run)])
                   :onClose #(rf/dispatch [::ev/close-drawer])}
     (when run
       [:> ui/Tabs
        {:activeKey (name (or tab :scope))
         :onChange #(rf/dispatch [::ev/drawer-tab (keyword %)])
         :items
         (clj->js
          [{:key "scope" :label "口径"
            :children (ui/el [:> ui/Descriptions {:column 1 :bordered true :size "small"
                                                  :styles {:label {:width 96}}
                                                  :items (clj->js (scope-items run))}])}
           {:key "sql" :label "SQL"
            :children (ui/el
                       (if (and can-sql? sql)
                         [:div
                          [:> ui/Space {:class "sql-meta"}
                           [:> ui/Tag {:icon (ui/i :database)} (get-in sql [:datasource :name])]
                           [:> ui/Text {:type "secondary"} (:dialect sql)]]
                          [:pre.sql (:sql sql)]
                          [:> ui/Table {:size "small" :pagination false :rowKey "k"
                                        :columns (clj->js [{:title "参数" :dataIndex "k"} {:title "值" :dataIndex "v"}])
                                        :dataSource (clj->js (for [[k v] (sort-by (comp str key) (:params sql))]
                                                               {:k (str ":" (name k)) :v (str v)}))}]]
                         [:> ui/Blank {:description "没有查看 SQL 的权限, 或本次未执行查询。"}]))}
           {:key "evidence" :label "理解过程"
            :children (ui/el [:> ui/Table {:size "small" :pagination false :rowKey "i"
                                           :columns (clj->js [{:title "原文片段" :dataIndex "span"}
                                                              {:title "链接对象" :dataIndex "target"}
                                                              {:title "途径" :dataIndex "via"}])
                                           :dataSource (clj->js (map-indexed (fn [i e] (assoc (select-keys e [:span :target :via]) :i i)) evidence))}])}
           {:key "timing" :label "耗时"
            :children (ui/el [:> ui/Table {:size "small" :pagination false :rowKey "k"
                                           :columns (clj->js [{:title "阶段" :dataIndex "k"} {:title "耗时" :dataIndex "v" :align "right"}])
                                           :dataSource (clj->js (for [[k v] (sort-by val > timings)] {:k (name k) :v (str v " ms")}))}])}])}])]))

;; ---------------------------------------------------------------- 输入框
(defn composer []
  (r/with-let [listening? (r/atom false)
               interim (r/atom "")
               base-draft (r/atom "")
               stop-fn (r/atom nil)
               stop-voice! (fn []
                             (when-let [f @stop-fn]
                               (reset! stop-fn nil)
                               (f))
                             (reset! listening? false)
                             (reset! interim ""))]
    (let [draft @(rf/subscribe [::subs/draft])
          send! #(do (stop-voice!) (rf/dispatch [::ev/ask draft]))
          toggle-voice!
          (fn []
            (if @listening?
              (stop-voice!)
              (if-not (voice/supported?)
                (ui/toast! :warning "当前浏览器不支持网页语音识别，请使用 Chrome / Edge，或直接用系统输入法的语音输入")
                (do
                  (reset! base-draft (str/trim (or draft "")))
                  (reset! interim "")
                  (let [stop (voice/start!
                              {:on-change (fn [txt]
                                            (reset! interim txt)
                                            (rf/dispatch-sync [::ev/set-draft
                                                               (str @base-draft (when (and (seq @base-draft) (seq txt)) " ") txt)])
                                            (r/flush))
                               :on-send (fn [q]
                                          (stop-voice!)
                                          (rf/dispatch [::ev/set-draft ""])
                                          (rf/dispatch [::ev/ask q]))
                               :on-end (fn [] (stop-voice!))
                               :on-error (fn [code]
                                           (stop-voice!)
                                           (ui/toast! :warning (voice/error-text code)))})]
                    (reset! stop-fn stop)
                    (reset! listening? true))))))]
      [:div.composer
       [:> ui/TextArea {:id "ask-input" :aria-label "输入问题" :variant "borderless" :value draft
                        :autoSize #js {:minRows 2 :maxRows 6}
                        :placeholder "口述或输入业务问题，例如：最近两年给公司挣钱最多的项目"
                        :onChange #(do (rf/dispatch-sync [::ev/set-draft (.. % -target -value)]) (r/flush))
                        :onKeyDown #(when (and (= "Enter" (.-key %)) (or (.-metaKey %) (.-ctrlKey %)))
                                      (.preventDefault %) (send!))}]
       (when @listening?
         [:div.voice-interim {:role "status"}
          [:span.voice-dot]
          (if (seq @interim) (str "正在聆听：" @interim) "正在聆听，请说出您的问题（句尾说“发送”可直接提交）…")])
       [:> ui/Flex {:justify "space-between" :align "center"}
        [:> ui/Text {:type "secondary" :class "hint"} "点击麦克风口述提问 · ⌘/Ctrl + Enter 发送 · 答案附带口径与 SQL"]
        [:> ui/Space {:size 8}
         [:> ui/Button {:type (if @listening? "primary" "text")
                        :danger @listening?
                        :class (when @listening? "voice-listening")
                        :icon (ui/i (if @listening? :stop :mic))
                        :aria-label (if @listening? "停止语音输入" "开始语音输入")
                        :title "点击开始语音输入，支持中文连续听写"
                        :onClick toggle-voice!} (if @listening? "停止" "语音")]
         [:> ui/Button {:type "text" :icon (ui/i :build) :class "ask-ddl-entry"
                        :title "按自然语言描述或数据样本生成建表语句"
                        :onClick #(rf/dispatch [::ev/navigate :ddl {}])} "智能建表"]
         [:> ui/Button {:type "primary" :icon (ui/i :send) :onClick send! :disabled (str/blank? draft)} "发送"]]]])
    (finally (stop-voice!))))

(def default-suggestions ["上个月各大区销售收入排名" "上个月华东大区各产品线销售收入同比" "今年每个月的销售收入趋势"
                          "今年各产线的产量和收率" "列出上个月被拒收的批次" "最近业绩怎么样?"])

(def zhongji-suggestions ["最近两年给公司挣钱最多的项目"
                          "今年每个月营收最高的项目"
                          "今年的营收和毛利是多少"
                          "今年各实验室负责人和实验一次成功率"
                          "各实验室设备开机率和空间利用率排名"
                          "我想表彰一些实验室的工作人员，你自己让 AI 定个表彰维度"])

(defn page []
  (let [ids @(rf/subscribe [::subs/run-ids])
        user @(rf/subscribe [::subs/user])
        catalog @(rf/subscribe [::subs/catalog])
        zhongji? (boolean (some #(= "metric.zj_revenue" (:ref %)) catalog))
        suggestions (if zhongji? zhongji-suggestions default-suggestions)]
    [:div.ask-page
     [conversations]
     [:section.ask-main
      [:div.thread
       (if (empty? ids)
         [:div.empty
          [:> ui/Title {:level 3} (if zhongji? "中机实验 · 今天想了解什么?" "今天想了解什么?")]
          [:> ui/Paragraph {:type "secondary"}
           (str (:display_name user) ", 可以直接口述或输入业务问题, 答案会附带指标口径、时间范围和数据来源。")]
          [:div.suggestions
           (for [s suggestions]
             ^{:key s}
             [:> ui/Button {:onClick #(rf/dispatch [::ev/ask s])} s])]]
         (for [id ids] ^{:key id} [answer/answer-card id]))]
      [composer]]
     [drawer]]))
