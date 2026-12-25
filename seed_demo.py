"""Synthetic exploration data for the disposable `dev.py serve` sandbox. Never run against production."""

HUB_LINKS = 45
HUB_MEMBERS = 30
CHAIN = ["월드 맵", "북쪽 숲", "버려진 사원", "봉인된 방", "고대 상자", "전설 보상"]


def seed(store):
    store.create("gamestudio")
    store.create("project:demo")

    def write(subject, relation, target, fact):
        row = dict(subject=subject, relation=relation, target=target, fact=fact, source="local:demo")
        return store.write("gamestudio", row)["id"]

    # KG-38 walkthrough rows (README: search "보행").
    walk = [
        write("보행", "검증", "접지", "발이 지면에서 미끄러지는지 확인한다."),
        write("보행", "사용", "루프", "첫 자세와 마지막 자세를 비교한다."),
        write("접지", "측정", "오차", "테스트용 측정 기준이다."),
    ]
    store.link("gamestudio", walk[0], "참조", walk[1])

    # Hub: one claim with many explicit links (link paging) and an entity shared by many claims.
    hub = write("전투 시스템", "설계 결정", "턴제", "데모 허브. 직접 연결과 공유 엔티티가 많다.")
    for i in range(HUB_LINKS):
        target = write(f"밸런스 항목 {i:02d}", "검증", f"수치 {i:02d}", "허브와 직접 연결된 데모 지식.")
        store.link("gamestudio", hub, "근거", target)
    for i in range(HUB_MEMBERS):
        write("전투 시스템", "구성", f"요소 {i:02d}", "허브 엔티티를 공유하는 데모 지식.")

    # Chain: each step shares an entity with the next and is linked to it, for multi-level expansion.
    steps = [
        write(a, "포함", b, f"{a}에서 {b}(으)로 이어지는 데모 경로.")
        for a, b in zip(CHAIN, CHAIN[1:])
    ]
    for a, b in zip(steps, steps[1:]):
        store.link("gamestudio", a, "다음", b)
    return dict(walk=walk, hub=hub, steps=steps)
