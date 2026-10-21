(ns hongchuang.askdata.subs
  (:require
   [hongchuang.askdata.router :as router]
   [re-frame.core :as rf]))

(rf/reg-sub ::user (fn [db _] (:user db)))
(rf/reg-sub ::booting? (fn [db _] (:booting? db)))
(rf/reg-sub ::login-error (fn [db _] (:login-error db)))
(rf/reg-sub ::conversations (fn [db _] (:conversations db)))
(rf/reg-sub ::active-conv (fn [db _] (:active-conv db)))
(rf/reg-sub ::draft (fn [db _] (:draft db)))
(rf/reg-sub ::catalog (fn [db _] (:catalog db)))
(rf/reg-sub ::drawer (fn [db _] (:drawer db)))
(rf/reg-sub ::run-ids (fn [db _] (get-in db [:runs :order])))
(rf/reg-sub ::run (fn [db [_ id]] (get-in db [:runs :by-id id])))
(rf/reg-sub ::view (fn [db [_ id]] (get-in db [:views id] :chart)))
(rf/reg-sub ::can? (fn [db [_ perm]] (boolean (some #{perm} (get-in db [:user :permissions])))))
(rf/reg-sub ::route (fn [db _] (:route db)))
(rf/reg-sub ::page-allowed? (fn [db [_ page]] (router/allowed? (get-in db [:user :permissions]) page)))
(rf/reg-sub ::sider-collapsed? (fn [db _] (boolean (:sider-collapsed? db))))
