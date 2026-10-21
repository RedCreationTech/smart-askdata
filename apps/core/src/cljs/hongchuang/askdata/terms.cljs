(ns hongchuang.askdata.terms
  "同义词管理页的状态与事件 (06 §3.4): 列表 (筛选/批量审核)、新建与编辑、CSV 导入、测试链接。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def kinds [["synonym" "同义词" "一个说法 → 一个指标 / 维度 / 数据集"]
            ["value_alias" "值别名" "一个说法 → 维度的一个或几个取值"]
            ["ambiguous" "歧义词" "一个说法有多种口径, 问到时必定让用户选"]])
(def kind-name (into {} (map (juxt first second)) kinds))
(def source-name {"manual" "手工" "import" "导入" "feedback" "问数反馈" "document" "文档"})
(def status-view {"approved" ["success" "生效"] "draft" ["processing" "待审核"] "rejected" ["default" "已拒绝"]})

(defn blank-term [] {:text "" :kind "synonym" :target nil})

(defn form->body
  "编辑表单 → 接口参数 (target 按类型整理)。"
  [{:keys [text kind target dim values metrics]}]
  {:text (str/trim (str text)) :kind kind
   :target (case kind
             "value_alias" {:dim dim :values (vec values)}
             "ambiguous" (vec metrics)
             target)})

(defn term->form [{:keys [id text kind target]}]
  (cond-> {:id id :text text :kind kind}
    (= kind "synonym") (assoc :target target)
    (= kind "value_alias") (assoc :dim (:dim target) :values (vec (:values target)))
    (= kind "ambiguous") (assoc :metrics (vec target))))

(defn form-error [{:keys [text kind target dim values metrics]}]
  (cond
    (str/blank? text) "请填写说法"
    (and (= kind "synonym") (str/blank? target)) "请选择目标对象"
    (and (= kind "value_alias") (or (str/blank? dim) (empty? values))) "请选择维度并填写至少一个取值"
    (and (= kind "ambiguous") (< (count metrics) 2)) "歧义词至少选择两个指标"
    :else nil))

;; ---------------------------------------------------------------- 加载
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:terms :loading?] true)
    :fx [[:http {:url "/semantic/terms?status=all" :on-ok [::loaded] :on-err [::failed]}]
         [:http {:url "/semantic/changes" :on-ok [:hongchuang.askdata.model.events/changes-loaded]}]
         (when-not (get-in db [:model :meta])
           [:http {:url "/semantic/meta" :on-ok [:hongchuang.askdata.model.events/meta-loaded]}])]}))

(rf/reg-event-db ::loaded (fn [db [_ r]] (update db :terms assoc :items (:items r) :loading? false :error nil
                                                  :checked (vec (filter (set (map :id (:items r))) (get-in db [:terms :checked]))))))
(rf/reg-event-db ::failed (fn [db [_ e]] (update db :terms assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::set-filter (fn [db [_ k v]] (assoc-in db [:terms :filter k] v)))
(rf/reg-event-db ::check (fn [db [_ ids]] (assoc-in db [:terms :checked] (vec ids))))

(defn- after-write [db toast]
  {:db (-> db (assoc-in [:terms :saving?] false) (update :model dissoc :synonyms))
   :toast [:success toast]
   :fx [[:dispatch [::load]]
        ;; 测试链接的结果基于工作区, 改完同义词后重新测一次
        (when-let [q (not-empty (get-in db [:terms :link :question]))] [:dispatch [::link-test q]])]})

(rf/reg-event-fx
 ::write-failed
 (fn [{:keys [db]} [_ e]]
   {:db (-> db (assoc-in [:terms :saving?] false) (assoc-in [:terms :editor :error] (err-msg e)))
    :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 新建 / 编辑
(rf/reg-event-db ::open-editor (fn [db [_ form]] (assoc-in db [:terms :editor] {:open? true :form (merge (blank-term) form)})))
(rf/reg-event-db ::close-editor (fn [db _] (assoc-in db [:terms :editor] {:open? false})))
(rf/reg-event-db ::edit (fn [db [_ k v]] (-> db (assoc-in [:terms :editor :form k] v) (assoc-in [:terms :editor :error] nil))))

(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:terms :editor])]
     (if-let [e (form-error form)]
       {:db (assoc-in db [:terms :editor :error] e)}
       {:db (assoc-in db [:terms :saving?] true)
        :http {:method (if (:id form) "PUT" "POST")
               :url (str "/semantic/terms" (when (:id form) (str "/" (:id form))))
               :body (form->body form)
               :on-ok [::saved (if (:id form) "已修改 (草稿, 发布后生效)" "已添加 (草稿, 发布后生效)")]
               :on-err [::write-failed]}}))))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} [_ toast]]
   (-> (after-write db toast) (update :db assoc-in [:terms :editor] {:open? false}))))

;; ---------------------------------------------------------------- 审核 / 删除
(rf/reg-event-fx
 ::review
 (fn [{:keys [db]} [_ ids status]]
   {:db (assoc-in db [:terms :saving?] true)
    :http {:method "POST" :url "/semantic/terms-review" :body {:ids (vec ids) :status status}
           :on-ok [::reviewed status (count ids)] :on-err [::write-failed]}}))

(rf/reg-event-fx
 ::reviewed
 (fn [{:keys [db]} [_ status n _]]
   (-> (after-write db (str (if (= "approved" status) "已采纳 " "已拒绝 ") n " 条"
                            (when (= "approved" status) " (发布后生效)")))
       (update :db assoc-in [:terms :checked] []))))

(rf/reg-event-fx
 ::delete
 (fn [{:keys [db]} [_ ids]]
   {:db (assoc-in db [:terms :saving?] true)
    :fx (vec (for [[i id] (map-indexed vector ids)]
               [:http {:method "DELETE" :url (str "/semantic/terms/" id)
                       :on-ok (if (= i (dec (count ids))) [::deleted (count ids)] [::noop])
                       :on-err [::write-failed]}]))}))

(rf/reg-event-db ::noop (fn [db _] db))
(rf/reg-event-fx
 ::deleted
 (fn [{:keys [db]} [_ n _]]
   (-> (after-write db (str "已删除 " n " 条 (发布后生效)")) (update :db assoc-in [:terms :checked] []))))

;; ---------------------------------------------------------------- CSV 导入
(rf/reg-event-db ::open-import (fn [db _] (assoc-in db [:terms :import] {:open? true :csv "" :result nil})))
(rf/reg-event-db ::close-import (fn [db _] (assoc-in db [:terms :import :open?] false)))
(rf/reg-event-db ::import-csv (fn [db [_ s]] (-> db (assoc-in [:terms :import :csv] s) (assoc-in [:terms :import :result] nil))))

(rf/reg-event-fx
 ::import
 (fn [{:keys [db]} [_ dry-run?]]
   {:db (assoc-in db [:terms :import :busy?] true)
    :http {:method "POST" :url "/semantic/terms-import" :body {:csv (get-in db [:terms :import :csv]) :dry_run dry-run?}
           :on-ok [::imported dry-run?] :on-err [::import-failed]}}))

(rf/reg-event-fx
 ::imported
 (fn [{:keys [db]} [_ dry-run? r]]
   (if dry-run?
     {:db (update-in db [:terms :import] assoc :busy? false :result r)}
     (-> (after-write db (str "已导入 " (:imported r) " 条 (草稿, 发布后生效)"))
         (update :db assoc-in [:terms :import] {:open? false})))))

(rf/reg-event-fx
 ::import-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:terms :import :busy?] false) :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 测试链接
(rf/reg-event-db ::link-source (fn [db [_ v]] (assoc-in db [:terms :link :source] v)))

(rf/reg-event-fx
 ::link-test
 (fn [{:keys [db]} [_ q]]
   (let [q (str/trim (str q))]
     (when-not (str/blank? q)
       {:db (update-in db [:terms :link] assoc :question q :loading? true :error nil)
        :http {:method "POST" :url "/semantic/link-test"
               :body {:question q :source (get-in db [:terms :link :source] "workspace")}
               :on-ok [::linked q] :on-err [::link-failed q]}}))))

(rf/reg-event-db
 ::linked
 (fn [db [_ q r]] (cond-> db (= q (get-in db [:terms :link :question])) (update-in [:terms :link] assoc :loading? false :result r))))

(rf/reg-event-db
 ::link-failed
 (fn [db [_ q e]] (cond-> db (= q (get-in db [:terms :link :question])) (update-in [:terms :link] assoc :loading? false :error (err-msg e)))))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:terms db)))

(defn visible [items {:keys [status kind q]}]
  (let [q (str/lower-case (str/trim (or q "")))]
    (filter #(and (or (nil? status) (= "all" status) (= status (:status %)))
                  (or (nil? kind) (= kind (:kind %)))
                  (or (str/blank? q)
                      (some (fn [s] (str/includes? (str/lower-case (str s)) q)) [(:text %) (:target_text %) (pr-str (:target %))])))
            items)))

(rf/reg-sub
 ::rows
 :<- [::state]
 (fn [{items :items flt :filter} _]
   (let [f (merge {:status "all"} flt)]
     {:items (vec (visible items f))
      :counts (merge {"all" (count items)} (frequencies (map :status items)))
      :broken (count (filter #(and (seq (:broken %)) (= "approved" (:status %))) items))})))
