(ns hongchuang.askdata.evaluation
  "评测页的状态与事件 (06 §3.8): 运行列表与详情 (运行中自动轮询)、发起评测、用例管理与导入。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def check-names {"intent" "意图" "plan" "计划" "clarify" "澄清" "reject" "拒答" "row_policy" "行级权限"
                  "result" "结果" "result_rows" "行数" "chart" "图表" "sql_executed" "未执行 SQL" "trace" "追溯"
                  "pipeline" "链路" "check" "检查"})

;; ---------------------------------------------------------------- 加载
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:eval :loading?] true)
    :fx [[:http {:url "/eval/runs" :on-ok [::runs-loaded] :on-err [::failed]}]
         [:http {:url "/eval/cases" :on-ok [::cases-loaded] :on-err [::failed]}]
         (when-not (get-in db [:model :releases])
           [:http {:url "/releases" :on-ok [:hongchuang.askdata.model.events/releases-loaded]}])]}))

(rf/reg-event-fx
 ::runs-loaded
 (fn [{:keys [db]} [_ r]]
   (let [items (:items r)
         current (or (get-in db [:eval :run-id]) (:id (first items)))]
     {:db (update db :eval assoc :runs items :loading? false :error nil)
      :fx [(when current [:dispatch [::open-run current]])]})))

(rf/reg-event-db ::cases-loaded (fn [db [_ r]] (update db :eval assoc :cases (:items r))))
(rf/reg-event-db ::failed (fn [db [_ e]] (update db :eval assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::set-tab (fn [db [_ t]] (assoc-in db [:eval :tab] t)))

;; ---------------------------------------------------------------- 运行详情 (运行中每 2 秒刷新)
(rf/reg-event-fx
 ::open-run
 (fn [{:keys [db]} [_ id]]
   {:db (update db :eval assoc :run-id id :expanded [])
    :http {:url (str "/eval/runs/" id) :on-ok [::run-loaded id] :on-err [::failed]}}))

(rf/reg-event-fx
 ::run-loaded
 (fn [{:keys [db]} [_ id r]]
   (when (= id (get-in db [:eval :run-id]))
     (let [running? (= "running" (:status r))
           was-running? (= "running" (get-in db [:eval :run :status]))
           on-page? (= :eval (get-in db [:route :name]))]
       {:db (-> db
                (assoc-in [:eval :run] r)
                (update-in [:eval :runs] (fn [rs] (mapv #(if (= id (:id %)) (merge % (dissoc r :results)) %) rs))))
        :fx [(when (and running? on-page?) [:dispatch-later {:ms 2000 :dispatch [::poll id]}])
             (when (and was-running? (not running?))
               [:dispatch [::finished r]])]}))))

(rf/reg-event-fx
 ::poll
 (fn [{:keys [db]} [_ id]]
   (when (and (= id (get-in db [:eval :run-id])) (= :eval (get-in db [:route :name])))
     {:http {:url (str "/eval/runs/" id) :on-ok [::run-loaded id] :on-err [::failed]}})))

(rf/reg-event-fx
 ::finished
 (fn [_ [_ r]]
   (let [{:keys [passed total]} (:summary r)]
     {:toast [(if (= passed total) :success :warning) (str "评测完成: " passed " / " total " 通过")]
      :http {:url "/eval/cases" :on-ok [::cases-loaded]}})))

(rf/reg-event-db ::expand (fn [db [_ ks]] (assoc-in db [:eval :expanded] (vec ks))))
(rf/reg-event-db ::result-filter (fn [db [_ v]] (assoc-in db [:eval :result-filter] v)))

;; ---------------------------------------------------------------- 发起评测
(rf/reg-event-db
 ::open-start
 (fn [db [_ preset]]
   (assoc-in db [:eval :start] (merge {:open? true :scope "all" :tags [] :codes [] :notes "" :release-id nil} preset))))

(rf/reg-event-db ::close-start (fn [db _] (assoc-in db [:eval :start :open?] false)))
(rf/reg-event-db ::edit-start (fn [db [_ k v]] (assoc-in db [:eval :start k] v)))

(defn start-body [{:keys [scope tags codes notes release-id]} cases]
  (cond-> {:notes (not-empty (str/trim (str notes)))}
    release-id (assoc :release_id release-id)
    (= scope "tags") (assoc :tags (vec tags))
    (= scope "codes") (assoc :case_codes (vec codes))
    (= scope "failed") (assoc :case_codes (vec (for [c cases :when (and (:enabled c) (false? (:last_passed c)))] (:code c))))))

(rf/reg-event-fx
 ::start
 (fn [{:keys [db]} _]
   (let [body (start-body (get-in db [:eval :start]) (get-in db [:eval :cases]))]
     (if (and (contains? body :case_codes) (empty? (:case_codes body)))
       {:toast [:warning "没有符合条件的用例"]}
       {:db (assoc-in db [:eval :start :busy?] true)
        :http {:method "POST" :url "/eval/runs" :body body :on-ok [::started] :on-err [::start-failed]}}))))

(rf/reg-event-fx
 ::started
 (fn [{:keys [db]} [_ r]]
   {:db (-> db (assoc-in [:eval :start] {:open? false}) (assoc-in [:eval :run-id] (:id r)) (assoc-in [:eval :tab] "runs"))
    :toast [:info (str "评测已开始, 共 " (:total r) " 个用例")]
    :fx [[:http {:url "/eval/runs" :on-ok [::runs-loaded]}]]}))

(rf/reg-event-fx
 ::start-failed
 (fn [{:keys [db]} [_ e]] {:db (assoc-in db [:eval :start :busy?] false) :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 用例
(rf/reg-event-fx
 ::toggle-case
 (fn [{:keys [db]} [_ id enabled]]
   {:db (update-in db [:eval :cases] (fn [cs] (mapv #(if (= id (:id %)) (assoc % :enabled enabled) %) cs)))
    :http {:method "PATCH" :url (str "/eval/cases/" id) :body {:enabled enabled} :on-ok [::noop] :on-err [::failed]}}))

(rf/reg-event-db ::noop (fn [db _] db))

(rf/reg-event-fx
 ::delete-case
 (fn [{:keys [db]} [_ id]]
   {:db (update-in db [:eval :cases] (fn [cs] (vec (remove #(= id (:id %)) cs))))
    :http {:method "DELETE" :url (str "/eval/cases/" id) :on-ok [::noop] :on-err [::failed]}
    :toast [:success "已删除用例"]}))
(rf/reg-event-db ::check-cases (fn [db [_ ids]] (assoc-in db [:eval :checked] (vec ids))))

(rf/reg-event-db ::open-import (fn [db _] (assoc-in db [:eval :import] {:open? true :yaml ""})))
(rf/reg-event-db ::close-import (fn [db _] (assoc-in db [:eval :import :open?] false)))
(rf/reg-event-db ::import-yaml (fn [db [_ s]] (assoc-in db [:eval :import :yaml] s)))

(rf/reg-event-fx
 ::import
 (fn [{:keys [db]} [_ demo?]]
   {:db (assoc-in db [:eval :import :busy?] true)
    :http {:method "POST" :url "/eval/cases-import"
           :body (if demo? {:demo true} {:yaml (get-in db [:eval :import :yaml])})
           :on-ok [::imported] :on-err [::import-failed]}}))

(rf/reg-event-fx
 ::imported
 (fn [{:keys [db]} [_ r]]
   {:db (assoc-in db [:eval :import] {:open? false})
    :toast [:success (str "已导入 " (:total r) " 个用例 (新增 " (:created r) ", 更新 " (:updated r) ")")]
    :http {:url "/eval/cases" :on-ok [::cases-loaded]}}))

(rf/reg-event-fx
 ::import-failed
 (fn [{:keys [db]} [_ e]] {:db (assoc-in db [:eval :import :busy?] false) :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:eval db)))

(rf/reg-sub
 ::all-tags
 :<- [::state]
 (fn [{:keys [cases]} _] (sort (distinct (mapcat :tags cases)))))
