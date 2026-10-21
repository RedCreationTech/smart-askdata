(ns hongchuang.askdata.trace
  "问答追溯 (管理视角): 从评测结果、问数运营、审计日志打开任一问答的完整记录。需要 eval.run 或 audit.read。"
  (:require
   [re-frame.core :as rf]))

(rf/reg-event-fx
 ::open
 (fn [{:keys [db]} [_ run-id]]
   {:db (assoc db :trace {:open? true :id run-id :loading? true :tab "answer"})
    :http {:url (str "/admin/runs/" run-id) :on-ok [::loaded run-id] :on-err [::failed run-id]}}))

(rf/reg-event-db
 ::loaded
 (fn [db [_ id r]] (cond-> db (= id (get-in db [:trace :id])) (update :trace assoc :loading? false :data r))))

(rf/reg-event-db
 ::failed
 (fn [db [_ id e]]
   (cond-> db (= id (get-in db [:trace :id]))
     (update :trace assoc :loading? false :error (get-in e [:error :message] "请求失败")))))

(rf/reg-event-db ::close (fn [db _] (assoc db :trace nil)))
(rf/reg-event-db ::tab (fn [db [_ t]] (assoc-in db [:trace :tab] t)))

(rf/reg-sub ::state (fn [db _] (:trace db)))

(def action-names
  {"ask" "提问" "plan.approve" "审批通过" "plan.deny" "权限拒绝" "plan.reject" "拒答" "sql.execute" "执行 SQL"
   "login" "登录" "model.publish" "发布语义模型" "release.activate" "切换生效版本" "run.view" "查看问答追溯"
   "semantic.bootstrap" "从 Schema 生成草稿" "semantic.labels" "修改名称" "term.approve" "审核同义词" "term.import" "导入同义词"
   "eval.run" "运行评测" "eval.import" "导入验收用例" "eval.case_from_run" "加为验收用例" "feedback.review" "处理差评"
   "user.create" "新建用户" "user.update" "修改用户" "role.save" "保存角色"
   "policy.row.save" "保存行级策略" "policy.row.delete" "删除行级策略" "policy.column.save" "保存列级策略"
   "policy.column.delete" "删除列级策略" "policy.metric_grant.add" "添加指标授权" "policy.metric_grant.delete" "删除指标授权"
   "policy.datasource_grant.add" "授权数据源" "policy.datasource_grant.remove" "取消数据源授权"
   "datasource.create" "登记数据源" "datasource.update" "修改数据源" "datasource.delete" "删除数据源"
   "datasource.test" "测试连接" "datasource.introspect" "扫描表结构"
   "kb.upload" "上传资料" "kb.update" "修改资料" "kb.reprocess" "重新解析资料" "kb.delete" "删除资料"
   "kb.answer" "按资料回答" "kb.suggestions.apply" "采纳资料中的口径建议"})

(defn action-name [a] (get action-names a a))
