(ns hongchuang.askdata.views.terms
  "同义词管理 (06 §3.4): 测试链接 (一句话 → 系统怎么理解, 没识别的说法一键补同义词) + 词条表格
  (筛选、批量采纳/拒绝/删除) + 新建/编辑对话框 + CSV 导入导出。所有修改进工作区, 发布后生效。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.model.subs :as ms]
   [hongchuang.askdata.terms :as t]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.model :as model]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(def kind-color {"synonym" "blue" "value_alias" "cyan" "ambiguous" "red"})
(def link-kind {"metric" ["指标" "metric"] "dimension" ["维度" "dimension"] "dataset" ["数据集" "dataset"]
                "value" ["维度值" "value"] "ambiguous" ["歧义词" "ambiguous"]})

;; ---------------------------------------------------------------- 测试链接
(defn- target-text [{:keys [kind label value_labels options]}]
  (case kind
    "value" (str label " = " (str/join "、" value_labels))
    "ambiguous" (str "歧义: " (str/join " / " (map :label options)))
    label))

(defn- segments
  "把规范化后的问句切成片段: 词典命中 / 时间 / 没识别 / 普通文字。"
  [{:keys [normalized links residual time]}]
  (let [n (count normalized)
        marks (make-array n)
        mark! (fn [start end v] (doseq [i (range start end)] (when-not (aget marks i) (aset marks i v))))]
    (doseq [[i l] (map-indexed vector links)] (mark! (:start l) (:end l) [:link i]))
    (doseq [s (:spans time) :let [i (str/index-of normalized (str/lower-case s))] :when i]
      (mark! i (+ i (count s)) [:time s]))
    (doseq [{:keys [text]} residual :let [i (str/index-of normalized text)] :when i]
      (mark! i (+ i (count text)) [:residual text]))
    (->> (range n)
         (partition-by #(aget marks %))
         (map (fn [idx] {:mark (aget marks (first idx)) :text (subs normalized (first idx) (inc (last idx)))})))))

(defn- sentence [res]
  [:div.link-sentence
   (for [[i {:keys [mark text]}] (map-indexed vector (segments res))]
     (with-meta
      (case (first mark)
       :link (let [{:keys [targets]} (nth (:links res) (second mark))
                   [kname cls] (link-kind (:kind (first targets)) ["" ""])]
               [:> ui/Tooltip {:title (ui/el [:div (for [[j tg] (map-indexed vector targets)]
                                                     ^{:key j} [:div (str (first (link-kind (:kind tg))) " · " (target-text tg)
                                                                          " (" (:via_label tg) ")")])])}
                [:span {:class (str "lk lk-" cls)} text [:sub kname]]])
       :time [:span.lk.lk-time text [:sub "时间"]]
       :residual [:> ui/Tooltip {:title "词典里没有这个说法"} [:span.lk.lk-unknown text [:sub "未识别"]]]
       [:span.lk-plain text])
      {:key i}))])

(defn- draft-view [{:keys [intent metrics dimensions filters clarify reject assumptions]}]
  (case intent
    "clarify" [:> ui/Alert {:type "warning" :showIcon true :title (str "会先让用户确认: " (:question clarify))
                            :description (when (seq (:options clarify)) (str "选项: " (str/join " / " (:options clarify))))}]
    "reject" [:> ui/Alert {:type "error" :showIcon true :title (:message reject)
                           :description (when (seq (:suggestions reject)) (str "建议问: " (str/join "、" (:suggestions reject))))}]
    [:> ui/Alert {:type "success" :showIcon true
                  :title (str "直接查询: " (str/join "、" (map :label metrics))
                              (when (seq dimensions) (str " · 按 " (str/join "、" (map :label dimensions))))
                              (when (seq filters) (str " · " (str/join "; " (for [f filters] (str (:label f) " " (:op f) " " (str/join "、" (:values f))))))))
                  :description (when (seq assumptions) (str "默认: " (str/join "; " assumptions)))}]))

(defn- residual-view [{:keys [text candidates]}]
  [:div.residual
   [:div [:span.lk.lk-unknown text] [:> ui/Text {:type "secondary"} " 词典里没有, 相近的说法:"]]
   (if (empty? candidates)
     [:> ui/Text {:type "secondary" :class "cell-sub"} "没有相近的对象 (向量召回不可用或都不相关)"]
     [:div.cands
      (for [{:keys [kind ref label score values] :as c} (take 4 candidates)]
        ^{:key (str ref (pr-str values))}
        [:> ui/Tooltip {:title (str "相似度 " score " · 匹配到 “" (:text c) "” · 点击添加为" (if (= kind "value") "值别名" "同义词"))}
         [:> ui/Button {:size "small" :icon (ui/i :plus)
                        :onClick #(rf/dispatch [::t/open-editor (if (= kind "value")
                                                                  {:text text :kind "value_alias" :dim ref :values values}
                                                                  {:text text :kind "synonym" :target ref})])}
          (str (first (link-kind kind)) " · " (if (= kind "value") (str label "=" (str/join "、" values)) label))
          [:span.score (.toFixed score 2)]]])])])

(defn link-panel []
  (let [{:keys [question loading? result error source]} (:link @(rf/subscribe [::t/state]))]
    [:> ui/Card {:title "测试链接" :size "small" :class "link-card"
                 :extra (ui/el [:> ui/Segmented {:size "small" :value (or source "workspace")
                                                 :options (clj->js [{:value "workspace" :label "工作区 (含未发布)"}
                                                                    {:value "release" :label "生效版本"}])
                                                 :onChange #(do (rf/dispatch-sync [::t/link-source %])
                                                                (when question (rf/dispatch [::t/link-test question])))}])}
     [:> ui/Search {:id "link-question" :aria-label "测试问句" :enterButton "测试" :loading (boolean loading?) :allowClear true
                    :placeholder "输入一句业务问题, 看系统怎么理解, 例如: 今年华东的营业额"
                    :defaultValue question :onSearch #(rf/dispatch [::t/link-test %])}]
     (cond
       error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "link-result"}]
       result
       [:div.link-result
        [sentence result]
        [draft-view (:draft result)]
        (for [r (:residual result)] ^{:key (:text r)} [residual-view r])])]))

;; ---------------------------------------------------------------- 新建 / 编辑
(defn- ref-options [{:keys [metrics dimensions datasets]}]
  (clj->js [{:label "指标" :options (for [m metrics] {:value (:ref m) :label (str (:label m) " · " (:ref m))})}
            {:label "维度" :options (for [d dimensions] {:value (:ref d) :label (str (:label d) " · " (:ref d))})}
            {:label "数据集" :options (for [d datasets] {:value (:ref d) :label (str (:label d) " · " (:ref d))})}]))

(defn editor []
  (let [{:keys [open? form error]} (:editor @(rf/subscribe [::t/state]))
        saving? (:saving? @(rf/subscribe [::t/state]))
        meta @(rf/subscribe [::ms/meta])
        edit #(fn [v] (sync! [::t/edit % (js->clj v)]))
        dim (some #(when (= (:dim form) (:ref %)) %) (:dimensions meta))]
    (when open?
      [:> ui/Modal {:open true :title (if (:id form) "编辑词条" "新建词条") :width 600 :destroyOnHidden true
                    :okText "保存" :cancelText "取消" :confirmLoading (boolean saving?)
                    :onOk #(rf/dispatch [::t/save]) :onCancel #(rf/dispatch [::t/close-editor])}
       [:> ui/Form {:layout "vertical" :requiredMark false}
        [:> ui/FormItem {:label "说法" :htmlFor "term-text" :extra "用户在问题里会怎么说, 如 “营业额”“感冒药”“业绩”"}
         [:> ui/Input {:id "term-text" :value (:text form) :maxLength 40
                       :onChange #(sync! [::t/edit :text (.. % -target -value)])}]]
        [:> ui/FormItem {:label "类型"}
         [:> ui/RadioGroup {:value (:kind form) :optionType "button" :onChange #(sync! [::t/edit :kind (.. % -target -value)])
                            :options (clj->js (for [[v l] t/kinds] {:value v :label l}))}]
         [:div.type-hint (some (fn [[v _ d]] (when (= v (:kind form)) d)) t/kinds)]]
        (case (:kind form)
          "synonym"
          [:> ui/FormItem {:label "指向" :htmlFor "term-target"}
           [:> ui/Select {:id "term-target" :showSearch true :optionFilterProp "label" :placeholder "选择指标、维度或数据集"
                          :value (:target form) :options (ref-options meta) :onChange (edit :target)}]]
          "value_alias"
          [:> ui/Row {:gutter 12}
           [:> ui/Col {:span 10}
            [:> ui/FormItem {:label "维度" :htmlFor "term-dim"}
             [:> ui/Select {:id "term-dim" :showSearch true :optionFilterProp "label" :placeholder "选择维度" :value (:dim form)
                            :options (clj->js (for [d (:dimensions meta)] {:value (:ref d) :label (str (:label d) " · " (:ref d))}))
                            :onChange #(do (sync! [::t/edit :dim %]) (sync! [::t/edit :values []]))}]]]
           [:> ui/Col {:span 14}
            [:> ui/FormItem {:label "取值" :htmlFor "term-values"
                             :extra (if (seq (:value_labels dim)) "从维度的取值中选择" "输入数据库里的取值后回车")}
             [:> ui/Select {:id "term-values" :mode (if (seq (:value_labels dim)) "multiple" "tags") :value (clj->js (:values form))
                            :tokenSeparators #js ["," "，"] :placeholder "取值"
                            :options (clj->js (for [[raw lbl] (:value_labels dim)] {:value (name raw) :label (str lbl)}))
                            :onChange (edit :values)}]]]]
          "ambiguous"
          [:> ui/FormItem {:label "可能指的指标" :htmlFor "term-metrics" :extra "问到这个说法时, 让用户在这些指标里选"}
           [:> ui/Select {:id "term-metrics" :mode "multiple" :optionFilterProp "label" :value (clj->js (:metrics form))
                          :options (clj->js (for [m (:metrics meta)] {:value (:ref m) :label (str (:label m) " · " (:ref m))}))
                          :onChange (edit :metrics)}]]
          nil)
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]])))

;; ---------------------------------------------------------------- CSV 导入
(defn import-modal []
  (let [{:keys [open? csv result busy?]} (:import @(rf/subscribe [::t/state]))]
    (when open?
      [:> ui/Modal {:open true :title "导入词条 (CSV)" :width 720 :destroyOnHidden true :onCancel #(rf/dispatch [::t/close-import])
                    :footer (ui/el [:> ui/Space {}
                                    [:> ui/Button {:onClick #(rf/dispatch [::t/close-import])} "取消"]
                                    [:> ui/Button {:loading (boolean (and busy? (nil? result))) :disabled (str/blank? csv)
                                                   :onClick #(rf/dispatch [::t/import true])} "预检"]
                                    [:> ui/Button {:type "primary" :loading (boolean (and busy? result))
                                                   :disabled (not (pos? (:valid result)))
                                                   :onClick #(rf/dispatch [::t/import false])}
                                     (if result (str "导入 " (:valid result) " 条") "导入")]])}
       [:> ui/Paragraph {:type "secondary"}
        "每行: 说法,类型,目标。类型写 同义词 / 值别名 / 歧义词; 目标写法: 同义词 = 指标/维度的名称或 ref, 值别名 = 维度=值1|值2, 歧义词 = 指标1|指标2。首行是表头时自动跳过。导出的文件可以直接改了再导入。"]
       [:> ui/Flex {:gap 8 :class "toolbar"}
        [:label.ant-btn.ant-btn-default.file-btn
         (ui/i :upload) " 选择 CSV 文件"
         [:input {:type "file" :accept ".csv,text/csv" :aria-label "选择 CSV 文件"
                  :on-change (fn [e] (when-let [f (aget (.. e -target -files) 0)]
                                       (-> (.text f) (.then #(rf/dispatch [::t/import-csv %])))))}]]]
       [:> ui/TextArea {:aria-label "CSV 内容" :rows 7 :class "mono" :value csv
                        :placeholder "说法,类型,目标\n营业额,同义词,销售收入\n感冒药,值别名,dim.product_category=感冒类\n业绩,歧义词,销售收入|销售目标"
                        :onChange #(sync! [::t/import-csv (.. % -target -value)])}]
       (when result
         [:div.import-result
          [:> ui/Alert {:type (if (seq (:errors result)) "warning" "success") :showIcon true
                        :title (str "共 " (:rows result) " 行, 可导入 " (:valid result) " 行"
                                    (when (seq (:errors result)) (str ", " (count (:errors result)) " 行有问题")))}]
          (when (seq (:errors result))
            [:> ui/Table {:size "small" :pagination false :rowKey "line" :scroll #js {:y 180}
                          :dataSource (clj->js (:errors result))
                          :columns (clj->js [{:title "行" :dataIndex "line" :width 60}
                                             {:title "说法" :dataIndex "text" :width 140}
                                             {:title "问题" :dataIndex "message"}])}])])])))

;; ---------------------------------------------------------------- 页面
(defn terms-page []
  (let [{:keys [loading? error checked saving?] flt :filter} @(rf/subscribe [::t/state])
        {:keys [items counts broken]} @(rf/subscribe [::t/rows])
        by-id (into {} (map (juxt :id identity)) items)
        rec #(get by-id (gobj/get % "id"))
        n (count checked)
        drafts (get counts "draft" 0)
        status (or (:status flt) "all")]
    [:div.page
     [model/changes-banner]
     (when (and (pos? drafts) (not= "draft" status))
       [:> ui/Alert {:type "info" :showIcon true :class "page-alert"
                     :title (str "有 " drafts " 条来自问数反馈的同义词建议待审核")
                     :description "用户在 “指标库里没有这个说法” 的澄清中选了某个指标, 系统据此建议把这个说法加为同义词。"
                     :action (ui/el [:> ui/Button {:size "small" :onClick #(rf/dispatch [::t/set-filter :status "draft"])} "去审核"])}])
     (when (pos? broken)
       [:> ui/Alert {:type "warning" :showIcon true :class "page-alert"
                     :title (str broken " 条生效词条指向的对象已废弃或不存在, 发布校验会报错, 请修改或删除")}])
     [:> ui/Row {:gutter 16 :align "top"}
      [:> ui/Col {:xs 24 :xl 16}
       [:> ui/Card {:title (ui/el [:span "同义词 " [:> ui/Text {:type "secondary"} (str (get counts "all" 0) " 条")]])
                    :extra (ui/el [:> ui/Space {}
                                   [:> ui/Button {:icon (ui/i :upload) :onClick #(rf/dispatch [::t/open-import])} "导入"]
                                   [:> ui/Button {:icon (ui/i :download) :href "/api/v1/semantic/terms-export"} "导出"]
                                   [:> ui/Button {:type "primary" :icon (ui/i :plus) :onClick #(rf/dispatch [::t/open-editor {}])} "新建词条"]])}
        [:> ui/Flex {:gap 12 :align "center" :wrap true :class "toolbar"}
         [:> ui/Segmented {:value status :onChange #(rf/dispatch [::t/set-filter :status %])
                           :options (clj->js (for [[v l] [["all" "全部"] ["approved" "生效"] ["draft" "待审核"] ["rejected" "已拒绝"]]]
                                               {:value v :label (str l " " (get counts v 0))}))}]
         [:> ui/Select {:aria-label "类型筛选" :allowClear true :placeholder "全部类型" :style {:width 120}
                        :value (:kind flt) :onChange #(rf/dispatch [::t/set-filter :kind %])
                        :options (clj->js (for [[v l] t/kinds] {:value v :label l}))}]
         [:> ui/Search {:id "term-search" :aria-label "搜索词条" :allowClear true :placeholder "搜索说法或目标" :style {:maxWidth 240}
                        :value (or (:q flt) "") :onChange #(sync! [::t/set-filter :q (.. % -target -value)])}]
         [:span.grow]
         (when (pos? n)
           [:> ui/Space {:size 6}
            [:> ui/Text {:type "secondary"} (str "已选 " n " 条")]
            [:> ui/Button {:size "small" :onClick #(rf/dispatch [::t/review checked "approved"]) :loading (boolean saving?)} "采纳"]
            [:> ui/Button {:size "small" :onClick #(rf/dispatch [::t/review checked "rejected"])} "拒绝"]
            [:> ui/Popconfirm {:title (str "删除选中的 " n " 条?") :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                               :onConfirm #(rf/dispatch [::t/delete checked])}
             [:> ui/Button {:size "small" :danger true} "删除"]]])]
        (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "toolbar"}])
        [:> ui/Table
         {:rowKey "id" :size "middle" :loading (boolean loading?)
          :pagination {:pageSize 15 :hideOnSinglePage true :showSizeChanger false}
          :rowSelection #js {:selectedRowKeys (clj->js checked) :preserveSelectedRowKeys true
                             :onChange (fn [ks] (sync! [::t/check (js->clj ks)]))
                             :getCheckboxProps (fn [r] #js {"aria-label" (str "选择 " (gobj/get r "text"))})}
          :dataSource (clj->js (map #(select-keys % [:id :text]) items))
          :locale #js {:emptyText (ui/el [:> ui/Blank {:description "没有符合条件的词条"}])}
          :columns
          (clj->js
           [{:title "说法" :key "text" :width 120 :render (fn [_ r] (ui/el [:b (:text (rec r))]))}
            {:title "类型" :key "kind" :width 80
             :render (fn [_ r] (let [k (:kind (rec r))] (ui/el [:> ui/Tag {:color (kind-color k)} (t/kind-name k)])))}
            {:title "指向" :key "target"
             :render (fn [_ r] (let [x (rec r)]
                                 (ui/el [:span (:target_text x)
                                         (when (seq (:broken x))
                                           [:> ui/Tooltip {:title (str "对象已废弃或不存在: " (str/join "、" (:broken x)))}
                                            [:> ui/Tag {:color "error" :class "broken-tag"} "悬空"]])])))}
            {:title "来源" :key "source" :width 90
             :render (fn [_ r] (let [x (rec r)]
                                 (ui/el [:> ui/Tooltip {:title (str (:created_by_name x) " · " (fmt/datetime (:created_at x)))}
                                         [:span (t/source-name (:source x) (:source x))]])))}
            {:title "状态" :key "status" :width 84
             :render (fn [_ r] (let [[b l] (t/status-view (:status (rec r)))] (ui/el [:> ui/Badge {:status b :text l}])))}
            {:title "" :key "act" :width 124
             :render (fn [_ r]
                       (let [x (rec r)]
                         (ui/el
                          [:> ui/Space {:size 2}
                           (when (= "draft" (:status x))
                             [:> ui/Button {:size "small" :type "link" :onClick #(rf/dispatch [::t/review [(:id x)] "approved"])} "采纳"])
                           (when (= "draft" (:status x))
                             [:> ui/Button {:size "small" :type "link" :onClick #(rf/dispatch [::t/review [(:id x)] "rejected"])} "拒绝"])
                           (when (not= "draft" (:status x))
                             [:> ui/Button {:size "small" :type "link" :aria-label (str "编辑 " (:text x))
                                            :onClick #(rf/dispatch [::t/open-editor (t/term->form x)])} "编辑"])
                           [:> ui/Popconfirm {:title (str "删除 “" (:text x) "”?") :okText "删除" :okButtonProps #js {:danger true}
                                              :cancelText "取消" :onConfirm #(rf/dispatch [::t/delete [(:id x)]])}
                            [:> ui/Button {:size "small" :type "text" :danger true :aria-label (str "删除 " (:text x)) :icon (ui/i :delete)}]]])))}])}]]]
      [:> ui/Col {:xs 24 :xl 8} [link-panel]]]
     [editor]
     [import-modal]]))
