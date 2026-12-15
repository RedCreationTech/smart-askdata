(ns hongchuang.askdata.views.kb
  "知识库页面 (06 §3.10): 上传资料 (拖拽多文件) · 文档表格 (状态轮询) · 片段预览 · 检索测试 · 从资料提取口径建议。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.kb :as k]
   [hongchuang.askdata.ui :as ui]
   [hongchuang.askdata.views.model :as model]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(def file-icon {"pdf" :file-pdf "docx" :file-word "xlsx" :file-excel "csv" :file-excel "pptx" :file-ppt "md" :file-md})
(def status-badge {"pending" ["processing" "解析中"] "parsed" ["processing" "建索引中"] "indexed" ["success" "可用"]
                   "failed" ["error" "失败"]})
(def count-unit {"pdf" "页" "xlsx" "个工作表" "csv" "个工作表" "pptx" "张幻灯片"})

(defn- size-text [n]
  (cond (nil? n) "" (< n 1024) (str n " B") (< n 1048576) (str (js/Math.round (/ n 1024)) " KB")
        :else (str (.toFixed (/ n 1048576) 1) " MB")))

(defn- role-names [roles all]
  (let [names (into {} (map (juxt :code :name)) all)]
    (if (seq roles) (str/join "、" (map #(names % %) roles)) "所有人")))

(defn highlight
  "把命中的关键词标出来: tokens 为检索返回的 matched (双字/单词), 相邻命中连成一段。"
  [text tokens]
  (let [toks (->> tokens (remove str/blank?) (sort-by count >))]
    (if (empty? toks)
      [text]
      (let [text (str text)
            re (js/RegExp. (str "(" (str/join "|" (map #(str/replace % #"[.*+?^${}()|\[\]\\]" "\\$&") toks)) ")+") "gi")]
        (loop [out [] last 0 ms (es6-iterator-seq (.matchAll text re))]
          (if-let [m (first ms)]
            (let [i (.-index m) s (aget m 0)]
              (recur (conj out (subs text last i) [:mark {:key i} s]) (+ i (count s)) (rest ms)))
            (conj out (subs text last))))))))

;; ---------------------------------------------------------------- 上传
(defn- read-file! [^js file]
  (if-let [msg (k/check-file (.-name file) (.-size file))]
    (rf/dispatch [::k/reject-file msg])
    (let [reader (js/FileReader.)]
      (set! (.-onload reader)
            (fn [] (let [url (.-result reader)]
                     (rf/dispatch [::k/upload {:file_name (.-name file) :content_base64 (subs url (inc (str/index-of url ",")))}]))))
      (.readAsDataURL reader file)))
  false)

(defn- upload-area [{:keys [roles upload-roles uploading]}]
  [:div.kb-upload
   [:> ui/Dragger {:multiple true :accept k/accept :showUploadList false :beforeUpload read-file!
                   :aria-label "上传资料"}
    [:p.ant-upload-drag-icon (ui/i :inbox)]
    [:p.ant-upload-text (if (pos? uploading) (str "正在上传 " uploading " 个文件…") "点击或把文件拖到这里上传")]
    [:p.ant-upload-hint "PDF、Word (.docx)、Excel (.xlsx / .csv)、PPT (.pptx)、TXT、Markdown, 单个不超过 20 MB; 扫描件 PDF 暂不支持"]]
   [:> ui/Flex {:gap 8 :align "center" :class "kb-upload-roles"}
    [:> ui/Text {:type "secondary"} "上传后可见范围"]
    [:> ui/Select {:mode "multiple" :allowClear true :placeholder "所有能问数的人" :style {:minWidth 260} :aria-label "可见范围"
                   :value (clj->js (or upload-roles [])) :onChange #(sync! [::k/set-upload-roles (js->clj %)])
                   :options (clj->js (for [{:keys [code name]} roles] {:value code :label name}))}]
    [:> ui/Tooltip {:title "问数时只在用户可见的资料里检索; 可以随时在 “编辑” 里修改"}
     [:span.hint-icon (ui/i :info)]]]])

(defn- upload-modal [{:keys [upload-open? uploading] :as st}]
  [:> ui/Modal {:open (boolean upload-open?) :title "上传资料" :width 640
                :onCancel #(rf/dispatch [::k/close-upload])
                :footer (ui/el [:> ui/Button {:type "primary" :onClick #(rf/dispatch [::k/close-upload])} "完成"])}
   [:> ui/Paragraph {:type "secondary"}
    "上传口径手册、制度文件、培训材料等业务资料: 问数时遇到 “怎么算 / 有什么规定” 这类问题会按资料回答并标注出处; "
    "也可以从资料中提取同义词与口径说明补充到语义层。"]
   [upload-area st]
   (when (pos? (or uploading 0))
     [:> ui/Text {:type "secondary"} (str "正在上传 " uploading " 个文件, 完成后会自动解析并出现在列表中。")])])

;; ---------------------------------------------------------------- 表格
(defn- doc-table [{:keys [items roles loading? selected]}]
  (let [by-id (into {} (map (juxt :id identity)) items)
        rec #(get by-id (gobj/get % "id"))]
    [:> ui/Table
     {:size "middle" :rowKey "id" :loading (boolean loading?) :pagination (if (> (count items) 20) #js {:pageSize 20} false)
      :tableLayout "fixed"
      :dataSource (clj->js (map #(select-keys % [:id]) items))
      :locale #js {:emptyText "还没有资料, 上传口径手册、制度文件或培训材料后, 问数时就能按资料回答"}
      :rowSelection #js {:selectedRowKeys (clj->js selected)
                         :getCheckboxProps (fn [r] #js {:disabled (not= "indexed" (:status (rec r)))
                                                        :aria-label (str "选择 " (:title (rec r)))})
                         :onChange (fn [ks] (sync! [::k/select (js->clj ks)]))}
      :columns
      (clj->js
       [{:title "资料" :key "t"
         :render (fn [_ r] (let [{:keys [id title file_name size_bytes uploaded_by_name created_at]} (rec r)]
                             (ui/el [:> ui/Flex {:gap 10 :align "center"}
                                     [:span.kb-file-icon (ui/i (file-icon (k/ext-of file_name) :file))]
                                     [:div.grow
                                      [:> ui/Button {:type "link" :class "kb-title" :onClick #(rf/dispatch [::k/open-preview id])} title]
                                      [:div.kb-meta
                                       [:> ui/Text {:type "secondary" :class "small" :ellipsis #js {:tooltip file_name}}
                                        (str file_name " · " (size-text size_bytes) " · " uploaded_by_name " " (fmt/datetime created_at))]]]])))}
        {:title "状态" :key "s" :width 104
         :render (fn [_ r] (let [{:keys [status error warnings]} (rec r)
                                 [b t] (status-badge status ["default" status])]
                             (ui/el [:span
                                     (if error
                                       [:> ui/Tooltip {:title error} [:> ui/Badge {:status b :text t}]]
                                       [:> ui/Badge {:status b :text t}])
                                     (when (seq warnings)
                                       [:> ui/Tooltip {:title (str/join "; " warnings)} [:span.kb-warn (ui/i :warning)]])])))}
        {:title "内容" :key "c" :width 110
         :render (fn [_ r] (let [{:keys [chunk_count page_count file_name status]} (rec r)]
                             (ui/el [:span
                                     (when (= "indexed" status) (str chunk_count " 个片段"))
                                     (when (and (= "indexed" status) page_count (count-unit (k/ext-of file_name)))
                                       [:div [:> ui/Text {:type "secondary" :class "small"} (str page_count " " (count-unit (k/ext-of file_name)))]])])))}
        {:title "可见范围" :key "v" :width 110 :render (fn [_ r] (role-names (:roles (rec r)) roles))}
        {:title "" :key "a" :width 190 :align "right"
         :render (fn [_ r] (let [{:keys [id title status] :as d} (rec r)]
                             (ui/el [:> ui/Space {:size 0}
                                     [:> ui/Button {:type "link" :size "small" :disabled (not= "indexed" status)
                                                    :aria-label (str "提取口径建议 " title)
                                                    :onClick #(rf/dispatch [::k/open-suggest [id]])} "口径建议"]
                                     [:> ui/Button {:type "link" :size "small" :aria-label (str "编辑 " title)
                                                    :onClick #(rf/dispatch [::k/open-edit d])} "编辑"]
                                     [:> ui/Popconfirm {:title (str "删除 “" title "”?") :description "删除后问数不再引用这份资料"
                                                        :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                                                        :onConfirm #(rf/dispatch [::k/delete id])}
                                      [:> ui/Button {:type "link" :size "small" :danger true :aria-label (str "删除 " title)} "删除"]]])))}])}]))

;; ---------------------------------------------------------------- 检索测试
(def kind-text
  {"knowledge" ["success" "知识类问法: 问数时有相关资料就直接按资料回答"]
   "maybe" ["info" "问数时: 语义层里没有对应的指标时, 按资料回答"]
   "data" ["default" "数据问题: 问数时照常查数; 只有因为没有对应指标而拒答时, 附上相关资料"]})

(defn- search-card [{:keys [search items]}]
  (let [{:keys [query loading? result error]} search
        ready (count (filter #(= "indexed" (:status %)) items))]
    [:> ui/Card {:title "检索测试" :class "kb-search-card"
                 :extra (ui/el [:> ui/Tooltip {:title "在全部可用的资料里检索, 看问数时会引用哪些片段 (问数时只检索用户可见的资料)"}
                                [:span.hint-icon (ui/i :info)]])}
     [:> ui/Search {:placeholder "输入一个问题, 如: 回款率怎么算?" :enterButton "检索" :aria-label "检索测试问题"
                    :value (or query "") :loading (boolean loading?) :disabled (zero? ready)
                    :onChange #(sync! [::k/search-input (.. % -target -value)])
                    :onSearch #(rf/dispatch [::k/search %])}]
     (when (zero? ready) [:> ui/Text {:type "secondary" :class "small"} "上传并解析完成后可以检索"])
     (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "kb-gap"}])
     (when result
       (let [[kt txt] (kind-text (:kind result))
             hits (:hits result)]
         [:div.kb-results
          [:> ui/Tag {:color kt :class "kb-kind"} txt]
          (if (empty? hits)
            [:> ui/Blank {:image (.-PRESENTED_IMAGE_SIMPLE ui/Blank) :description "没有检索到片段"}]
            (for [{:keys [chunk_id title location content score relevant matched]} hits]
              ^{:key chunk_id}
              [:div.kb-hit {:class (when-not relevant "weak")}
               [:> ui/Flex {:gap 6 :align "center" :wrap true}
                [:> ui/Tag {:color (if relevant "green" "default")} (if relevant "相关" "不够相关")]
                [:> ui/Text {:strong true} title]
                (when (seq location) [:> ui/Text {:type "secondary" :class "small"} location])
                [:span.grow]
                [:> ui/Text {:type "secondary" :class "small"} (str "得分 " (.toFixed score 2))]]
               [:div.kb-snippet (into [:<>] (highlight content matched))]]))]))]))

;; ---------------------------------------------------------------- 预览
(defn- preview-drawer [{:keys [preview items roles]}]
  (when preview
    (let [{:keys [id chunks loading? q error]} preview
          d (some #(when (= id (:id %)) %) items)
          shown (if (str/blank? q) chunks (filter #(str/includes? (:content %) q) chunks))]
      [:> ui/Drawer {:open true :size 760 :title (:title d) :onClose #(rf/dispatch [::k/close-preview])
                     :extra (ui/el [:> ui/Space {}
                                    [:> ui/Button {:icon (ui/i :download) :href (str "/api/v1/kb/documents/" id "/file")} "下载原文件"]
                                    [:> ui/Button {:icon (ui/i :reload) :onClick #(rf/dispatch [::k/reprocess id])} "重新解析"]])}
       [:> ui/Descriptions {:size "small" :column 2 :bordered true :class "kb-gap"
                            :items (clj->js [{:label "文件" :children (:file_name d)}
                                             {:label "大小" :children (size-text (:size_bytes d))}
                                             {:label "状态" :children (second (status-badge (:status d)))}
                                             {:label "片段" :children (str (:chunk_count d) " 个")}
                                             {:label "可见范围" :children (role-names (:roles d) roles)}
                                             {:label "上传" :children (str (:uploaded_by_name d) " · " (fmt/datetime (:created_at d)))}])}]
       (when (:error d) [:> ui/Alert {:type "error" :showIcon true :title "处理失败" :description (:error d) :class "kb-gap"}])
       (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :class "kb-gap"}])
       [:> ui/Search {:placeholder "在片段中查找" :allowClear true :aria-label "在片段中查找" :class "kb-gap"
                      :value (or q "") :onChange #(sync! [::k/preview-filter (.. % -target -value)])}]
       (if loading?
         [:> ui/Skeleton {:active true}]
         [:div.kb-chunks
          (for [{:keys [ordinal content metadata]} shown]
            ^{:key ordinal}
            [:div.kb-chunk
             [:div.kb-chunk-head [:span.kb-chunk-no (str "#" ordinal)] (or (not-empty (:location metadata)) "正文")]
             [:div.kb-chunk-body (into [:<>] (highlight content (when-not (str/blank? q) [q])))]])
          (when (and (seq chunks) (empty? shown)) [:> ui/Blank {:description "没有包含这段文字的片段"}])])])))

;; ---------------------------------------------------------------- 编辑
(defn- edit-modal [{:keys [edit roles]}]
  (when edit
    [:> ui/Modal {:open true :title "编辑资料" :okText "保存" :cancelText "取消" :confirmLoading (boolean (:saving? edit))
                  :onOk #(rf/dispatch [::k/save-edit]) :onCancel #(rf/dispatch [::k/close-edit])}
     [:> ui/Form {:layout "vertical"}
      [:> ui/FormItem {:label "标题" :htmlFor "kb-edit-title"}
       [:> ui/Input {:id "kb-edit-title" :value (:title edit) :maxLength 100 :onChange #(sync! [::k/edit :title (.. % -target -value)])}]]
      [:> ui/FormItem {:label "可见范围" :extra "不选 = 所有能问数的人; 选了角色后只有这些角色的用户问数时能检索到"}
       [:> ui/Select {:mode "multiple" :allowClear true :placeholder "所有能问数的人" :aria-label "编辑可见范围"
                      :value (clj->js (or (:roles edit) [])) :onChange #(sync! [::k/edit :roles (js->clj %)])
                      :options (clj->js (for [{:keys [code name]} roles] {:value code :label name}))}]]]]))

;; ---------------------------------------------------------------- 口径建议
(defn- source-line [{:keys [title location quote]}]
  [:> ui/Tooltip {:title (when quote (str "原文: " quote))}
   [:span.kb-src (ui/i :book) " " title (when (seq location) (str " · " location))]])

(def kind-name {"metric" "指标" "dimension" "维度" "dataset" "数据集"})

(defn- synonym-table [items {:keys [checked edits]}]
  [:> ui/Table
   {:size "small" :pagination false :rowKey "id" :class "kb-gap"
    :dataSource (clj->js (map #(select-keys % [:id]) items))
    :rowSelection #js {:selectedRowKeys (clj->js (filter checked (map :id items)))
                       :getCheckboxProps (fn [r] (let [x (some #(when (= (gobj/get r "id") (:id %)) %) items)]
                                                   #js {:disabled (= "conflict" (:status x)) :aria-label (str "采纳同义词 " (:text x))}))
                       :onSelect (fn [r on?] (sync! [::k/toggle-suggestion (gobj/get r "id") on?]))
                       :onSelectAll (fn [on? _ changed] (doseq [r changed] (rf/dispatch-sync [::k/toggle-suggestion (gobj/get r "id") on?])) (r/flush))}
    :columns
    (let [by (into {} (map (juxt :id identity)) items) rec #(get by (gobj/get % "id"))]
      (clj->js
       [{:title "说法" :key "t" :width 170
         :render (fn [_ r] (let [{:keys [id text]} (rec r)]
                             (ui/el [:> ui/Input {:size "small" :value (get edits id text) :maxLength 40 :aria-label (str "说法 " text)
                                                  :onChange #(sync! [::k/edit-suggestion id (.. % -target -value)])}])))}
        {:title "指向" :key "g" :width 150
         :render (fn [_ r] (let [{:keys [target_label target_kind]} (rec r)]
                             (ui/el [:span [:> ui/Tag {} (kind-name target_kind target_kind)] target_label])))}
        {:title "出处" :key "s" :render (fn [_ r] (ui/el [source-line (:source (rec r))]))}
        {:title "" :key "st" :width 190
         :render (fn [_ r] (let [{:keys [status message]} (rec r)]
                             (ui/el (if (= "conflict" status)
                                      [:> ui/Tag {:color "red"} message]
                                      [:span [:> ui/Tag {:color "blue"} "新"] (when message [:> ui/Text {:type "secondary" :class "small"} message])]))))}]))}])

(defn- definition-list [items {:keys [checked edits]}]
  [:div.kb-defs
   (for [{:keys [id label ref current text source]} items]
     ^{:key id}
     [:div.kb-def
      [:> ui/Checkbox {:checked (contains? checked id) :aria-label (str "采纳口径说明 " label)
                       :onChange #(sync! [::k/toggle-suggestion id (.. % -target -checked)])}
       [:> ui/Text {:strong true} label] " " [:> ui/Text {:type "secondary" :class "small"} ref]]
      [:div.kb-def-grid
       [:> ui/Text {:type "secondary"} "现在"]
       [:div.kb-def-current (if (str/blank? current) [:> ui/Text {:type "secondary"} "(没有口径说明)"] current)]
       [:> ui/Text {:type "secondary"} "建议"]
       [:> ui/TextArea {:autoSize #js {:minRows 1 :maxRows 4} :value (get edits id text) :aria-label (str "口径说明 " label)
                        :onChange #(sync! [::k/edit-suggestion id (.. % -target -value)])}]]
      [source-line source]])])

(defn- new-metric-list [items]
  [:div.kb-defs
   (for [{:keys [id label definition synonyms source] :as x} items]
     ^{:key id}
     [:div.kb-def
      [:> ui/Flex {:gap 8 :align "center"}
       [:> ui/Text {:strong true} label]
       (for [s synonyms] ^{:key s} [:> ui/Tag {} s])
       [:span.grow]
       [:> ui/Button {:size "small" :icon (ui/i :plus) :aria-label (str "新建指标 " label)
                      :onClick #(rf/dispatch [::k/new-metric x])} "新建指标"]]
      [:div.kb-def-current definition]
      [source-line source]])])

(defn- suggest-modal [{:keys [suggest]}]
  (when (:open? suggest)
    (let [{:keys [loading? error code result checked applying? failed]} suggest
          items (:items result)
          of (fn [t] (filter #(= t (:type %)) items))
          n (count (k/apply-items suggest))]
      [:> ui/Modal {:open true :width 1040 :title "从资料提取口径建议" :onCancel #(rf/dispatch [::k/close-suggest])
                    :mask #js {:closable false}
                    :footer (ui/el [:> ui/Flex {:gap 8 :align "center"}
                                    [:> ui/Text {:type "secondary"} "勾选的同义词与口径说明写入工作区草稿, 发布后问数生效"]
                                    [:span.grow]
                                    [:> ui/Button {:onClick #(rf/dispatch [::k/close-suggest])} "关闭"]
                                    [:> ui/Button {:type "primary" :disabled (zero? n) :loading (boolean applying?)
                                                   :onClick #(rf/dispatch [::k/apply-suggestions])} (str "写入工作区 (" n ")")]])}
       (cond
         loading? [:div.kb-loading [:> ui/Spin {:description "大模型正在阅读资料, 对照语义层找可以补充的说法与口径…" :size "large"}
                                    [:div {:style {:height 80}}]]]
         (= "llm.unavailable" code) [:> ui/TransientAlert {:type "warning" :showIcon true :title "没有配置大模型"
                                                   :description "提取口径建议需要大模型; 资料仍可用于问数时的检索与摘录回答。"}]
         error [:> ui/TransientAlert {:type "error" :showIcon true :title error}]
         (empty? items) [:> ui/Result {:status "success" :title "没有发现需要补充的内容"
                                       :subTitle (str "读取了 " (:chunks result) " 个片段, 资料里的说法与口径在语义层里都已经有了")}]
         :else
         [:div
          [:> ui/Text {:type "secondary"}
           (str "读取了 " (:chunks result) " 个片段 (模型 " (:model result) ")"
                (when (pos? (:failed_batches result 0)) (str ", " (:failed_batches result) " 批读取失败"))
                (when (:truncated result) ", 资料过长只读取了前 300 个片段"))]
          (when (seq failed)
            [:> ui/Alert {:type "warning" :showIcon true :class "kb-gap" :title "以下内容没有写入"
                          :description (ui/el [:ul (for [f failed] ^{:key (str (:type f) (:text f) (:ref f))} [:li (or (:text f) (:ref f)) ": " (:message f)])])}])
          (when (seq (of "synonym"))
            [:section.kb-section [:h4 (str "同义词 (" (count (of "synonym")) ")")]
             [:> ui/Text {:type "secondary" :class "small"} "资料里对已有指标、维度的其他叫法; 采纳后问数时这些说法能直接命中"]
             [synonym-table (of "synonym") suggest]])
          (when (seq (of "definition"))
            [:section.kb-section [:h4 (str "口径说明 (" (count (of "definition")) ")")]
             [:> ui/Text {:type "secondary" :class "small"} "资料中的计算方法与统计范围; 口径说明会显示在答案的指标标签上, 也用于回答 “怎么算”"]
             [definition-list (of "definition") suggest]])
          (when (seq (of "new_metric"))
            [:section.kb-section [:h4 (str "指标候选 (" (count (of "new_metric")) ")")]
             [:> ui/Text {:type "secondary" :class "small"} "资料里定义了、语义层还没有的指标; 新建时需要选择数据集并填写表达式"]
             [new-metric-list (of "new_metric")]])])])))

;; ---------------------------------------------------------------- 页面
(defn kb-page []
  (let [{:keys [items selected error] :as st} @(rf/subscribe [::k/state])
        n (count selected)
        ready (count (filter #(= "indexed" (:status %)) items))]
    [:div.page
     [model/changes-banner]
     [:> ui/Row {:gutter 16 :align "top"}
      [:> ui/Col {:xs 24 :xl 16}
       [:> ui/Card {:title (ui/el [:span "知识库 " [:> ui/Text {:type "secondary"} (str (count items) " 份资料, " ready " 份可用")]])
                    :extra (ui/el [:> ui/Space {}
                                   [:> ui/Button {:type "primary" :icon (ui/i :upload) :onClick #(rf/dispatch [::k/open-upload])}
                                    "上传资料"]
                                   [:> ui/Button {:icon (ui/i :bulb) :disabled (zero? n)
                                                  :onClick #(rf/dispatch [::k/open-suggest selected])}
                                    (if (pos? n) (str "从选中的 " n " 份资料提取口径建议") "提取口径建议")]])}
        [doc-table (assoc st :selected (or selected []))]]]
      [:> ui/Col {:xs 24 :xl 8} [search-card st]]]
     [upload-modal (assoc st :uploading (or (:uploading st) 0))]
     [preview-drawer st]
     [edit-modal st]
     [suggest-modal st]]))
