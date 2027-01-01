import os
import json
import joblib
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score, classification_report, confusion_matrix

# 1. Load dataset
df = pd.read_csv("dataset/water_flow_dataset.csv")
print("Original shape:", df.shape)

# 2. Data cleaning
df = df.drop_duplicates().dropna()
df = df[(df["inlet_lpm"] >= 0) & (df["outlet_lpm"] >= 0)]
print("Cleaned shape:", df.shape)

# 3. Features & Target
feature_cols = ["inlet_lpm", "outlet_lpm", "water_loss_lpm", "loss_ratio_pct"]
X = df[feature_cols]
y = df["leak_status"]  # 0=Normal, 1=Minor Leak, 2=Major Leak

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

# 4. Compare 3 models
models = {
    "Decision Tree": DecisionTreeClassifier(random_state=42, class_weight="balanced"),
    "Random Forest": RandomForestClassifier(n_estimators=120, random_state=42, class_weight="balanced"),
    "Gradient Boosting": GradientBoostingClassifier(random_state=42),
}

best_name = None
best_model = None
best_acc = 0.0
comparison = []

print("\n--- Model Comparison ---")
for name, model in models.items():
    model.fit(X_train, y_train)
    preds = model.predict(X_test)
    acc = round(accuracy_score(y_test, preds) * 100, 2)
    f1 = round(f1_score(y_test, preds, average="weighted") * 100, 2)
    comparison.append({"name": name, "accuracy": acc, "f1_score": f1})
    print(f"{name}: Accuracy={acc}% | F1={f1}%")
    if acc > best_acc:
        best_acc = acc
        best_name = name
        best_model = model

best_preds = best_model.predict(X_test)
print(f"\nBest Model: {best_name} ({best_acc}%)")
print("\nClassification Report:")
print(classification_report(y_test, best_preds, target_names=["Normal", "Minor Leak", "Major Leak"]))

# 5. Save model + metrics.json for website /metrics page
os.makedirs("model", exist_ok=True)
joblib.dump(best_model, "model/flow_model.pkl")

metrics_data = {
    "best_model": best_name,
    "best_accuracy": best_acc,
    "dataset_rows": int(len(df)),
    "features": feature_cols,
    "models": comparison,
    "confusion_matrix": confusion_matrix(y_test, best_preds).tolist(),
}
with open("model/metrics.json", "w") as f:
    json.dump(metrics_data, f, indent=2)

print("\nSaved: model/flow_model.pkl & model/metrics.json")