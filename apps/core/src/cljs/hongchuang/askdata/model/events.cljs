(ns hongchuang.askdata.model.events
  "指标管理 / 版本发布页面的事件 (06 §3.2 §3.6)。所有写操作只改工作区, 发布后才对问数生效。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.model.form :as form]
   [re-frame.core :as rf]))

(defn- err-msg [e] (get-in e [:error :message] "请求失败"))

;; ---------------------------------------------------------------- 列表与元数据
(rf/reg-event-fx
 ::load-list
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:model :loading?] true)
    :fx [[:http {:url "/semantic/objects?kind=metric" :on-ok [::list-loaded] :on-err [::failed :list]}]
         [:http {:url "/semantic/changes" :on-ok [::changes-loaded]}]
         [:http {:url "/semantic/terms" :on-ok [::terms-loaded]}]
         (when-not (get-in db [:model :meta])
           [:http {:url "/semantic/meta" :on-ok [::meta-loaded]}])]}))

(rf/reg-event-db ::list-loaded (fn [db [_ r]] (-> db (assoc-in [:model :items] (:items r)) (assoc-in [:model :loading?] false))))
(rf/reg-event-db ::changes-loaded (fn [db [_ r]] (assoc-in db [:model :changes] r)))
(rf/reg-event-db ::meta-loaded (fn [db [_ r]] (assoc-in db [:model :meta] r)))
(rf/reg-event-db
 ::terms-loaded
 (fn [db [_ r]]
   (assoc-in db [:model :synonyms] (reduce (fn [m {:keys [text target]}] (if (string? target) (update m target (fnil conj []) text) m))
                                           {} (:items r)))))
(rf/reg-event-db ::failed (fn [db [_ where e]] (-> db (assoc-in [:model :loading?] false) (assoc-in [:model :error] {:where where :message (err-msg e)}))))
(rf/reg-event-db ::set-query (fn [db [_ q]] (assoc-in db [:model :q] q)))
(rf/reg-event-db ::show-deprecated (fn [db [_ on?]] (assoc-in db [:model :show-deprecated?] on?)))
(rf/reg-event-db ::add-synonym-draft (fn [db [_ v]] (assoc-in db [:model :editor :synonym-draft] v)))

;; ---------------------------------------------------------------- 打开 / 新建
(def blank-preview {:time "this_year" :grain "month" :dimension ""})

(defn- editor-for [definition extra]
  (merge {:original definition :form definition :preview (assoc blank-preview :grain (if (= "simple" (:type definition)) "month" ""))
          :error nil :confirm nil :synonym-draft ""}
         extra))

(rf/reg-event-fx
 ::open
 (fn [{:keys [db]} [_ ref]]
   (if (= ref "new")
     ;; 从数据源页的“度量候选”进入时带预填 (数据集 + 字段), 其余仍需建模师确认口径
     (let [blank (form/blank-metric)
           prefill (get-in db [:model :prefill])]
       {:db (-> db
                (assoc-in [:model :editor] (assoc (editor-for blank {:new? true}) :form (merge-with #(if (map? %1) (merge %1 %2) %2) blank prefill)))
                (update :model dissoc :prefill))})
     {:db (assoc-in db [:model :editor :loading-ref] ref)
      :http {:url (str "/semantic/objects/" (js/encodeURIComponent ref)) :on-ok [::opened ref] :on-err [::open-failed ref]}})))

(rf/reg-event-db
 ::opened
 (fn [db [_ ref r]]
   (if (not= ref (get-in db [:model :editor :loading-ref]))
     db
     (let [keep-preview (when (= ref (get-in db [:model :editor :object :ref])) (get-in db [:model :editor :preview]))]
       (assoc-in db [:model :editor]
                 (editor-for (:definition r)
                             (cond-> {:object (:object r) :used-by (:used_by r) :terms (:terms r) :history (:history r)}
                               keep-preview (assoc :preview keep-preview))))))))

(rf/reg-event-db
 ::open-failed
 (fn [db [_ ref e]] (assoc-in db [:model :editor] {:error (str ref ": " (err-msg e))})))

(rf/reg-event-fx
 ::discard-and-go
 (fn [{:keys [db]} _]
   (let [target (get-in db [:model :editor :confirm :target])]
     {:db (update-in db [:model :editor] #(assoc % :form (:original %) :confirm nil))
      :navigate target})))

(rf/reg-event-db ::cancel-confirm (fn [db _] (assoc-in db [:model :editor :confirm] nil)))

;; ---------------------------------------------------------------- 编辑
(rf/reg-event-db ::edit (fn [db [_ path v]] (assoc-in db (into [:model :editor :form] path) v)))
(rf/reg-event-db ::switch-type (fn [db [_ t]] (update-in db [:model :editor :form] form/switch-type t)))
(rf/reg-event-db ::add-filter (fn [db _] (update-in db [:model :editor :form :filters] (fnil conj []) {:ref "" :op "in" :values []})))
(rf/reg-event-db ::remove-filter (fn [db [_ i]] (update-in db [:model :editor :form :filters] #(let [v (vec %)] (vec (concat (subvec v 0 i) (subvec v (inc i))))))))
(rf/reg-event-db ::reset-form (fn [db _] (update-in db [:model :editor] #(assoc % :form (:original %) :error nil))))

(rf/reg-event-db
 ::toggle-allowed
 (fn [db [_ whitelist?]]
   (assoc-in db [:model :editor :form :allowed_dimensions] (if whitelist? [] "reachable"))))

(rf/reg-event-db
 ::set-allowed-dims
 (fn [db [_ refs]] (assoc-in db [:model :editor :form :allowed_dimensions] (vec refs))))

;; ---------------------------------------------------------------- 保存 / 废弃
(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} _]
   (let [{:keys [form new? object]} (get-in db [:model :editor])
         definition (form/->definition form)
         metric-refs (map :ref (get-in db [:model :meta :metrics]))
         errs (form/local-errors form metric-refs)]
     (if (seq errs)
       {:db (assoc-in db [:model :editor :error] {:message "请先修正表单中的问题" :fields errs})
        :toast [:error "请先修正表单中的问题"]}
       {:db (update-in db [:model :editor] assoc :saving? true :error nil)
        :http (if new?
                {:method "POST" :url "/semantic/objects" :body {:kind "metric" :definition definition}
                 :on-ok [::saved (:ref definition) true] :on-err [::save-failed]}
                {:method "PUT" :url (str "/semantic/objects/" (js/encodeURIComponent (:ref object)))
                 :body {:definition definition :revision (:revision object)
                        :note (if (= "deprecated" (:status object)) "恢复" "编辑器保存")}
                 :on-ok [::saved (:ref definition) false] :on-err [::save-failed]})}))))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} [_ ref created? r]]
   {:db (-> db
            (update-in [:model :editor] assoc :saving? false :loading-ref ref)
            (update-in [:model :editor] #(assoc % :original (:form %)))
            (update :model dissoc :meta))
    :toast [:success (str "已保存到工作区 (revision " (:revision r) "), 发布后对问数生效")]
    :fx [[:dispatch [::load-list]]
         (if created?
           [:navigate [:metric {:ref ref}]]
           [:http {:url (str "/semantic/objects/" (js/encodeURIComponent ref)) :on-ok [::opened ref]}])]}))

(rf/reg-event-fx
 ::save-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update-in db [:model :editor] assoc :saving? false
                  :error {:message (err-msg e) :code (get-in e [:error :code]) :status (:status e)})
    :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::reload-latest
 (fn [{:keys [db]} _]
   (let [ref (get-in db [:model :editor :object :ref])]
     {:db (update-in db [:model :editor] assoc :loading-ref ref :error nil)
      :http {:url (str "/semantic/objects/" (js/encodeURIComponent ref)) :on-ok [::opened ref]}})))

(rf/reg-event-fx
 ::deprecate
 (fn [{:keys [db]} _]
   (let [{:keys [ref revision]} (get-in db [:model :editor :object])]
     {:http {:method "POST" :url (str "/semantic/objects/" (js/encodeURIComponent ref) "/deprecate")
             :body {:revision revision} :on-ok [::deprecated] :on-err [::save-failed]}})))

(rf/reg-event-fx
 ::deprecated
 (fn [{:keys [db]} _]
   {:db (-> db (assoc-in [:model :editor] nil) (update :model dissoc :meta))
    :toast [:success "已废弃, 发布后问数不再使用该指标"]
    :fx [[:dispatch [::load-list]] [:navigate [:metrics {}]]]}))

;; ---------------------------------------------------------------- 同义词
(rf/reg-event-fx
 ::add-synonym
 (fn [{:keys [db]} [_ text]]
   (let [ref (get-in db [:model :editor :object :ref])
         t (str/trim (str text))]
     (when (and ref (seq t))
       {:db (assoc-in db [:model :editor :synonym-draft] "")
        :http {:method "POST" :url "/semantic/terms" :body {:text t :kind "synonym" :target ref}
               :on-ok [::terms-changed] :on-err [::save-failed]}}))))

(rf/reg-event-fx
 ::delete-synonym
 (fn [_ [_ id]]
   {:http {:method "DELETE" :url (str "/semantic/terms/" id) :on-ok [::terms-changed] :on-err [::save-failed]}}))

(rf/reg-event-fx
 ::terms-changed
 (fn [{:keys [db]} _]
   (let [ref (get-in db [:model :editor :object :ref])]
     {:db (assoc-in db [:model :editor :loading-ref] ref)
      :fx [[:http {:url (str "/semantic/objects/" (js/encodeURIComponent ref)) :on-ok [::opened ref]}]
           [:http {:url "/semantic/changes" :on-ok [::changes-loaded]}]
           [:http {:url "/semantic/terms" :on-ok [::terms-loaded]}]]})))

;; ---------------------------------------------------------------- 试算
(rf/reg-event-db ::preview-opt (fn [db [_ k v]] (assoc-in db [:model :editor :preview k] v)))

(rf/reg-event-fx
 ::preview
 (fn [{:keys [db]} _]
   (let [{:keys [form preview]} (get-in db [:model :editor])
         definition (form/->definition form)]
     {:db (update-in db [:model :editor :preview] assoc :loading? true :error nil)
      :http {:method "POST" :url "/semantic/preview"
             :body {:metric definition :dimension (:dimension preview) :time (:time preview) :grain (:grain preview)}
             :on-ok [::previewed definition] :on-err [::preview-failed]}})))

(rf/reg-event-db
 ::previewed
 (fn [db [_ definition r]]
   (update-in db [:model :editor :preview] assoc :loading? false :result (form/with-formats r definition))))

(rf/reg-event-db
 ::preview-failed
 (fn [db [_ e]]
   (update-in db [:model :editor :preview] assoc :loading? false :result nil
              :error {:message (err-msg e) :errors (get-in e [:error :errors])})))

;; ---------------------------------------------------------------- 版本与发布
(rf/reg-event-fx
 ::load-releases
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:model :releases-loading?] true)
    :fx [[:http {:url "/releases" :on-ok [::releases-loaded] :on-err [::failed :releases]}]
         [:http {:url "/semantic/changes" :on-ok [::changes-loaded]}]]}))

(rf/reg-event-db ::releases-loaded (fn [db [_ r]] (-> db (assoc-in [:model :releases] (:items r)) (assoc-in [:model :releases-loading?] false))))

(rf/reg-event-fx
 ::open-publish
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:model :publish] {:open? true :validating? true :label "" :notes "" :step :check})
    :fx [[:http {:url "/semantic/changes" :on-ok [::changes-loaded]}]
         [:http {:method "POST" :url "/semantic/validate" :on-ok [::validated] :on-err [::validate-failed]}]
         ;; 有验收用例且有评测权限时, 默认发布前先评测 (06 §3.6 校验 → 评测 → 生效)
         (when (some #{"eval.run"} (get-in db [:user :permissions]))
           [:http {:url "/eval/cases" :on-ok [::eval-cases-loaded]}])]}))

(rf/reg-event-db
 ::eval-cases-loaded
 (fn [db [_ r]]
   (let [n (count (filter :enabled (:items r)))]
     (cond-> db (get-in db [:model :publish :open?]) (update-in [:model :publish] assoc :cases n :eval? (pos? n))))))

(rf/reg-event-db ::validated (fn [db [_ r]] (update-in db [:model :publish] assoc :validating? false :validation r)))
(rf/reg-event-db ::validate-failed (fn [db [_ e]] (update-in db [:model :publish] assoc :validating? false :error (err-msg e))))
(rf/reg-event-db ::publish-field (fn [db [_ k v]] (assoc-in db [:model :publish k] v)))
(rf/reg-event-fx
 ::close-publish
 (fn [{:keys [db]} _]
   (let [{:keys [candidate activated?]} (get-in db [:model :publish])]
     (cond-> {:db (assoc-in db [:model :publish] nil)}
       (and candidate (not activated?))
       (assoc :toast [:info (str "候选版本 " (:version_label candidate) " 已保存, 未生效; 可在 “版本与发布” 里查看评测结果并激活")]
              :dispatch [::load-releases])))))

(rf/reg-event-fx
 ::publish
 (fn [{:keys [db]} _]
   (let [{:keys [label notes eval?]} (get-in db [:model :publish])]
     {:db (update-in db [:model :publish] assoc :publishing? true :error nil)
      :http {:method "POST" :url "/releases"
             :body {:version_label (when-not (str/blank? label) label) :notes notes :activate (not eval?)}
             :on-ok (if eval? [::candidate-created] [::published]) :on-err [::publish-failed]}})))

;; ---------------------------------------------------------------- 发布前评测: 候选版本 → 评测 → 激活
(rf/reg-event-fx
 ::candidate-created
 (fn [{:keys [db]} [_ r]]
   {:db (update-in db [:model :publish] assoc :publishing? false :step :eval :candidate r :eval-run {:status "starting"})
    :http {:method "POST" :url "/eval/runs"
           :body {:release_id (:release_id r) :notes (str "发布前评测 · " (:version_label r))}
           :on-ok [::pre-eval-started] :on-err [::pre-eval-failed]}}))

(rf/reg-event-fx
 ::pre-eval-started
 (fn [{:keys [db]} [_ {:keys [id total]}]]
   {:db (assoc-in db [:model :publish :eval-run] {:id id :status "running" :summary {:total total :done 0}})
    :dispatch-later {:ms 1200 :dispatch [::pre-eval-poll id]}}))

(rf/reg-event-fx
 ::pre-eval-poll
 (fn [{:keys [db]} [_ id]]
   (when (= id (get-in db [:model :publish :eval-run :id]))
     {:http {:url (str "/eval/runs/" id) :on-ok [::pre-eval-polled id] :on-err [::pre-eval-failed]}})))

(rf/reg-event-fx
 ::pre-eval-polled
 (fn [{:keys [db]} [_ id run]]
   (when (= id (get-in db [:model :publish :eval-run :id]))
     (cond-> {:db (assoc-in db [:model :publish :eval-run] run)}
       (= "running" (:status run)) (assoc :dispatch-later {:ms 2000 :dispatch [::pre-eval-poll id]})))))

(rf/reg-event-db
 ::pre-eval-failed
 (fn [db [_ e]] (update-in db [:model :publish] assoc :eval-run nil :eval-error (err-msg e))))

(rf/reg-event-fx
 ::activate-candidate
 (fn [{:keys [db]} _]
   (let [{:keys [candidate]} (get-in db [:model :publish])]
     {:db (assoc-in db [:model :publish :publishing?] true)
      :http {:method "POST" :url (str "/releases/" (:release_id candidate) "/activate")
             :on-ok [::published (assoc candidate :evaluated? true)] :on-err [::publish-failed]}})))

(rf/reg-event-fx
 ::published
 (fn [{:keys [db]} [_ r]]
   (let [open-ref (get-in db [:model :editor :object :ref])]
     {:db (assoc-in db [:model :publish] nil)
      :toast [:success (str (if (:evaluated? r) "已激活 " "已发布并激活 ") (:version_label r) ", 问数已使用新版本"
                            (when (seq (:warnings r)) (str " · " (count (:warnings r)) " 条提醒")))]
      :fx [[:dispatch [::load-releases]] [:dispatch [::load-list]]
           [:http {:url "/catalog" :on-ok [:hongchuang.askdata.events/catalog-loaded]}]
           (when open-ref [:dispatch [::reload-latest]])]})))

(rf/reg-event-db
 ::publish-failed
 (fn [db [_ e]]
   (update-in db [:model :publish] assoc :publishing? false :error (err-msg e)
              :validation (when-let [errs (get-in e [:error :errors])] {:ok false :errors errs}))))

;; ---------------------------------------------------------------- 版本对比 (06 §3.6)
(rf/reg-event-fx
 ::open-diff
 (fn [{:keys [db]} [_ id against]]
   (let [against (or against "previous")]
     {:db (assoc-in db [:model :diff] {:open? true :id id :against against :loading? true})
      :http {:url (str "/releases/" id "/diff?against=" against) :on-ok [::diff-loaded id against] :on-err [::diff-failed]}})))

(rf/reg-event-db
 ::diff-loaded
 (fn [db [_ id against r]]
   (cond-> db (= [id against] ((juxt :id :against) (get-in db [:model :diff])))
     (update-in [:model :diff] assoc :loading? false :data r :error nil))))

(rf/reg-event-db ::diff-failed (fn [db [_ e]] (update-in db [:model :diff] assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::close-diff (fn [db _] (assoc-in db [:model :diff] nil)))

(rf/reg-event-fx
 ::activate
 (fn [_ [_ {:keys [id version_label]}]]
   {:http {:method "POST" :url (str "/releases/" id "/activate") :on-ok [::activated version_label] :on-err [::failed :releases]}}))

(rf/reg-event-fx
 ::activated
 (fn [_ [_ label _r]]
   {:toast [:success (str "已切换到 " label ", 之后的问数使用该版本")]
    :fx [[:dispatch [::load-releases]]
         [:http {:url "/catalog" :on-ok [:hongchuang.askdata.events/catalog-loaded]}]]}))

(rf/reg-event-db ::dismiss-error (fn [db _] (update db :model dissoc :error)))
