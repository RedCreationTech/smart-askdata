(ns hongchuang.askdata.policy
  "计划级 Policy Guard (03 §6.1): 数据源授权、指标授权、列级策略 (维度 allow/mask/deny)、行级策略注入。纯函数, 不做 IO。

  输入:
    user     {:id 1 :roles #{\"analyst\"} :attributes {:regions [\"华东大区\"]}}
    policies {:datasource-grants {\"analyst\" #{\"erp\"}}
              :metric-grants     [{:role \"analyst\" :selector \"tag:财务口径\" :effect \"deny\"} ...]
              :row-policies      [{:id 1 :role \"analyst\" :dim_ref \"dim.region\" :op \"in\"
                                   :value_expr \"${user.regions}\" :scope {:datasources [\"erp\"]}
                                   :exempt_roles #{\"admin\"} :enabled true} ...]
              :column-policies   [{:role \"analyst\" :dim_ref \"dim.customer_name\" :mode \"mask\"} ...]}   ; role nil = 所有角色
  输出:
    {:decision :approved :injected [...] :column_masks [{:ref :mode \"mask\"}] :datasources #{...}}  或
    {:decision :denied :message \"...\" :rule :metric|:datasource|:column|:row}"
  (:require
   [clojure.set :as set]
   [clojure.string :as str]
   [hongchuang.askdata.plan.schema :as schema]
   [hongchuang.askdata.semantic.release :as rel]))

(defn- deny [rule message & {:as extra}]
  (merge {:decision :denied :rule rule :message message} extra))

;; ---------------------------------------------------------------- 数据源
(defn plan-datasources [model plan]
  (set (map #(rel/datasource-of model %) (rel/plan-base-datasets model plan))))

(defn- check-datasources [model user policies plan]
  (let [allowed (apply set/union #{} (map #(get-in policies [:datasource-grants %]) (:roles user)))
        needed  (plan-datasources model plan)
        missing (set/difference needed allowed)]
    (when (seq missing)
      (deny :datasource (str "你没有访问数据源“" (str/join "、" (map #(get-in model [:datasources % :name] %) missing))
                             "”的权限")))))

;; ---------------------------------------------------------------- 指标
(defn- selector-matches? [model selector metric-ref]
  (cond
    (= selector "*") true
    (str/starts-with? selector "tag:") (contains? (set (get-in model [:metrics metric-ref :tags])) (subs selector 4))
    :else (= selector metric-ref)))

(defn metric-allowed? [model user policies metric-ref]
  (let [grants (filter #(contains? (:roles user) (:role %)) (:metric-grants policies))
        match  #(selector-matches? model (:selector %) metric-ref)]
    (and (some #(and (= "allow" (:effect %)) (match %)) grants)
         (not-any? #(and (= "deny" (:effect %)) (match %)) grants))))

(defn- check-metrics [model user policies plan]
  (let [refs (->> (:metrics plan)
                  (mapcat (fn [{:keys [ref]}] (cons ref (rel/atomic-metrics model ref))))
                  distinct)]
    (when-let [bad (first (remove #(metric-allowed? model user policies %) refs))]
      (deny :metric (str "你没有查看指标“" (rel/label model bad) "”的权限")))))

;; ---------------------------------------------------------------- 列级策略
(def ^:private strictness {"allow" 0 "mask" 1 "deny" 2})

(defn column-mode
  "用户对某维度的模式 allow / mask / deny。每个角色依次取: 该角色的策略 → 所有角色的策略 → 维度的 sensitive 默认
  (none → allow); 用户有多个角色时取最宽松的 (与指标授权 “任一角色允许即可” 一致)。"
  [model user policies dim]
  (let [dflt (get {"mask" "mask" "deny" "deny"} (get-in model [:dimensions dim :sensitive]) "allow")
        ps (filter #(= dim (:dim_ref %)) (:column-policies policies))
        for-all (some #(when (nil? (:role %)) (:mode %)) ps)
        mode-of (fn [role] (or (some #(when (and role (= role (:role %))) (:mode %)) ps) for-all dflt))]
    (first (sort-by strictness (map mode-of (or (seq (:roles user)) [nil]))))))

(defn- check-columns
  "计划里用到的维度: deny → 拒绝; mask → 可以分组/列出但结果脱敏, 不能按它筛选 (否则可以用筛选试探原值)。"
  [model user policies plan]
  (let [uses (for [[path ref] (schema/plan-refs plan) :when (str/starts-with? (str ref) "dim.")]
               [(if (#{:filters} (first path)) :filter :show) ref])
        mode (memoize #(column-mode model user policies %))]
    (or (some (fn [[_ ref]] (when (= "deny" (mode ref)) (deny :column (str "你没有查看“" (rel/label model ref) "”的权限")))) uses)
        (some (fn [[use ref]] (when (and (= :filter use) (= "mask" (mode ref)))
                                (deny :column (str "“" (rel/label model ref) "”对你是脱敏显示的, 不能按它筛选"))))
              uses)
        {:column_masks (vec (for [ref (distinct (map second uses)) :when (= "mask" (mode ref))] {:ref ref :mode "mask"}))})))

;; ---------------------------------------------------------------- 行级策略
(defn- expand-values [value-expr user]
  (if-let [[_ attr] (re-matches #"\$\{user\.([a-zA-Z_]+)\}" (str/trim value-expr))]
    (let [v (get-in user [:attributes (keyword attr)])]
      (cond (nil? v) [] (sequential? v) (vec v) :else [v]))
    (vec (read-string value-expr))))

(defn- applicable? [policy user datasources]
  (and (:enabled policy true)
       (or (nil? (:role policy)) (contains? (:roles user) (:role policy)))
       (empty? (set/intersection (:roles user) (set (:exempt_roles policy))))
       (let [scope (set (get-in policy [:scope :datasources]))]
         (or (empty? scope) (seq (set/intersection scope datasources))))))

(defn- user-filter-conflict
  "用户过滤值被策略完全排除时返回被排除的值。"
  [plan dim allowed]
  (let [allowed (set (map str allowed))]
    (some (fn [{:keys [ref op values]}]
            (when (and (= ref dim) (#{"=" "in"} op) (seq values)
                       (empty? (set/intersection (set (map str values)) allowed)))
              values))
          (:filters plan))))

(defn- row-policies [model user policies plan]
  (let [dss   (plan-datasources model plan)
        bases (rel/plan-base-datasets model plan)]
    (reduce
     (fn [acc policy]
       (if-not (applicable? policy user dss)
         acc
         (let [dim     (:dim_ref policy)
               allowed (expand-values (:value_expr policy) user)]
           (cond
             (some #{"*"} allowed) acc
             (empty? allowed)
             (reduced (deny :row (str "你的账号没有配置“" (rel/label model dim) "”数据范围, 请联系管理员")))

             (not-every? #(rel/reachable? model % (rel/dim-dataset model dim)) bases)
             ;; fail closed: 策略范围内的数据无法按该维度限制 → 拒绝
             (reduced (deny :row (str "该问题涉及的数据无法按“" (rel/label model dim) "”进行权限限制, 已拒绝执行")))

             :else
             (if-let [vals (user-filter-conflict plan dim allowed)]
               (reduced (deny :row (str "你没有" (str/join "、" vals) "的数据权限。你的数据范围为："
                                        (str/join "、" allowed))
                              :excluded vals))
               (update acc :injected conj {:ref dim :op "in" :values allowed :policy_id (:id policy)}))))))
     {:injected []}
     (:row-policies policies))))

;; ---------------------------------------------------------------- 联邦查询策略
(defn- physical-dimension
  "把语义维度解析成联邦引擎可执行的物理表字段规则。"
  [model dim-ref]
  (let [d (get-in model [:dimensions dim-ref])
        dataset (get-in model [:datasets (:dataset d)])]
    (when (and d dataset (string? (:expr d)))
      {:source (:datasource dataset)
       :schema (get-in dataset [:source :schema])
       :table (get-in dataset [:source :table])
       :column (:expr d)})))

(defn federation-rules
  "把当前用户的语义行列策略下沉为物理表规则。查询引用相关表时由联邦引擎强制执行；
  策略字段无法解析或物理列不存在时，执行端 fail closed。"
  [model user policies sources]
  (let [sources (set sources)
        row-rules
        (mapcat
         (fn [p]
           (when (and (applicable? p user sources)
                      (not (some #{"*"} (expand-values (:value_expr p) user))))
             (let [physical (physical-dimension model (:dim_ref p))
                   values (expand-values (:value_expr p) user)
                   scope (set (get-in p [:scope :datasources]))
                   affected (if (seq scope) (set/intersection sources scope) sources)
                   base {:kind "row" :required true :values values
                         :policy_id (:id p) :ref (:dim_ref p)}]
               (if (and physical (contains? sources (:source physical)))
                 [(merge base physical)]
                 ;; 策略适用但无法落到本次查询中的物理表：显式交给执行端 fail closed，
                 ;; 不能因为维度缺失或跨库路径不可解析而悄悄省略权限规则。
                 (for [source affected] (assoc base :source source))))))
         (:row-policies policies))
        column-rules
        (for [[ref _] (:dimensions model)
              :let [mode (column-mode model user policies ref)
                    physical (physical-dimension model ref)]
              :when (and physical (contains? sources (:source physical)) (#{"mask" "deny"} mode))]
          (merge {:kind "column" :mode mode :ref ref} physical))]
    (->> (concat row-rules column-rules)
         distinct
         vec)))

;; ---------------------------------------------------------------- 入口
(defn approve [model user policies plan]
  (if-not (#{"metric_query" "detail_query"} (:intent plan))
    {:decision :approved :injected [] :column_masks [] :datasources #{}}
    (or (check-datasources model user policies plan)
        (when (= "metric_query" (:intent plan)) (check-metrics model user policies plan))
        (let [c (check-columns model user policies plan)]
          (if (= :denied (:decision c))
            c
            (let [r (row-policies model user policies plan)]
              (if (= :denied (:decision r))
                r
                {:decision :approved :injected (:injected r) :column_masks (:column_masks c)
                 :datasources (plan-datasources model plan)})))))))

(defn injected-summary [model injected]
  (when (seq injected)
    (str "已按你的数据权限限定为："
         (str/join "；" (map #(str (rel/label model (:ref %)) " " (str/join "、" (:values %))) injected)))))

(defn masks-summary [model masks]
  (when (seq masks)
    (str "按你的数据权限, 结果中“" (str/join "、" (map #(rel/label model (:ref %)) masks)) "”已脱敏")))

(defn access-summary
  "答案卡片上的权限说明: 注入的行级过滤 + 脱敏的列。"
  [model {:keys [injected column_masks]}]
  (not-empty (str/join "；" (remove nil? [(injected-summary model injected) (masks-summary model column_masks)]))))
