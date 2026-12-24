"""Public checks against small installed projects, including the Rust crate layout."""
from tests.test_install import ProjectCase

COMPONENTS = 'component "crates/order" as Orders'
CLASSES = """' @file crates/order/src/domain.rs
interface Store {
    +save(id: u32): bool
}
' @file crates/order/src/infra.rs
class DiskStore
DiskStore ..|> Store
' @file crates/order/src/usecases.rs
class CreateOrder {
    +execute(id: u32): bool
}
CreateOrder ..> Store"""
CASES = """actor Buyer
usecase "买家下单" as Place
Buyer --> Place"""
FLOW = """actor Buyer
participant CreateOrder
participant Store
Buyer -> CreateOrder : execute(id)
alt enabled
CreateOrder -> Store : save(id)
else disabled
CreateOrder --> Buyer : rejected
end"""
DOMAIN = "pub trait Store { fn save(&self, id: u32) -> bool; }"
INFRA = """use crate::domain::Store;
pub struct DiskStore;
impl Store for DiskStore {
    fn save(&self, id: u32) -> bool { id != 0 }
}"""
SOURCE = """use crate::domain::Store;
pub struct CreateOrder<S: Store>(pub S);
impl<S: Store> CreateOrder<S> {
    pub fn execute(&self, id: u32) -> bool { self.0.save(id) }
    fn helper(&self) {}
}"""


class DiagramCase(ProjectCase):
    def diagram(self, name, body):
        self.write("architecture/" + name + ".puml", "@startuml\n" + body + "\n@enduml\n")

    def setUp(self):
        super().setUp()
        self.cli("init", "--language=rust")
        self.diagram("components", COMPONENTS)
        self.diagram("modules/order/classes", CLASSES)
        self.diagram("usecases", CASES)
        self.diagram("modules/order/sequences/Place", FLOW)

    def source(self):
        self.write("crates/order/Cargo.toml", '[package]\nname="order"\nversion="0.1.0"\nedition="2021"\n')
        self.write("crates/order/src/lib.rs", "pub mod domain;\npub mod infra;\npub mod usecases;\n")
        self.write("crates/order/src/domain.rs", DOMAIN)
        self.write("crates/order/src/infra.rs", INFRA)
        self.write("crates/order/src/usecases.rs", SOURCE)

    def ok(self, *args):
        result = self.check(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def fails(self, detail, *args):
        result = self.check(*args)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(detail, result.stdout)
        return result.stdout


class Design(DiagramCase):
    def test_design_before_coding_and_impact(self):
        self.ok("--design")
        self.assertIn("crates/order/src/usecases.rs", self.ok("--impact", "Place"))
        for item in ("Store", "crates/order/src/domain.rs", "Orders"):
            output = self.ok("--impact", item)
            for name in ("CreateOrder", "DiskStore", "sequences/Place.puml"):
                self.assertIn(name, output)
        self.fails("Missing", "--impact", "Missing")
        self.cli("upgrade")
        self.ok("--design")

    def test_reject_broken_links_locations_and_unsupported_syntax(self):
        for path, original, broken, detail in [
            ("components", COMPONENTS, COMPONENTS + '\nOrders ..> Ghost', "Ghost"),
            ("components", COMPONENTS, COMPONENTS + '\ncomponent "crates/c" as C\nOrders ..> C\nC ..> Orders', "环"),
            ("modules/order/classes", CLASSES, CLASSES.replace("crates/order", "../order"), "../order"),
            ("modules/order/classes", CLASSES, CLASSES.replace("crates/order", "crates/bad"), "crates/bad"),
            ("modules/order/classes", CLASSES, CLASSES + "\nclass Store", "Store"),
            ("modules/order/classes", CLASSES, CLASSES + "\n!include outside", "!include"),
            ("usecases", CASES, CASES.replace("Place", "Missing"), "Place"),
            ("modules/order/sequences/Place", FLOW, FLOW.replace("save(", "typo("), "typo"),
            ("modules/order/sequences/Place", FLOW, FLOW.replace("Store", "Unknown"), "Unknown"),
            ("modules/order/sequences/Place", FLOW, FLOW.removesuffix("end"), "end"),
        ]:
            with self.subTest(detail=detail):
                self.diagram(path, broken)
                self.fails(detail, "--design")
                self.diagram(path, original)
        (self.root / "architecture/modules/order/sequences/Place.puml").unlink()
        self.fails("Place", "--design")

    def test_uml_install_does_not_require_fake_business_code(self):
        target = self.root / "fresh"
        target.mkdir()
        self.root = target
        self.cli("init", "--language=rust", "--uml")
        self.ok()
        self.write("crates/order/src/domain.rs", DOMAIN)
        self.fails("components.puml")
        self.cli("upgrade")
        self.fails("components.puml")


class Structure(DiagramCase):
    def test_rust_inline_test_doubles_are_not_business_types(self):
        self.source()
        self.write("crates/order/src/domain.rs", DOMAIN + """
#[cfg(test)]
mod tests {
    struct Fake;
    impl super::Store for Fake { fn save(&self, id: u32) -> bool { id != 0 } }
}
""")
        self.ok()
        self.write("crates/order/src/domain.rs", self.read("crates/order/src/domain.rs") + "pub struct Outside;")
        self.fails("Outside")

    def test_other_language_member_signatures(self):
        self.diagram("components", 'component "modules/cart" as Cart')
        self.diagram("modules/order/sequences/Place", "Buyer -> CreateOrder : execute(id)")
        for suffix, method, good in [
            ("ts", "+execute(id: number): boolean", "export class CreateOrder { execute(id: number): boolean { return true; } }"),
            ("hpp", "+execute(id: int): bool", "class CreateOrder { public: bool execute(int id); };"),
            ("go", "+execute(id: int): bool", "package cart\ntype CreateOrder struct{}\nfunc (c CreateOrder) execute(id int) bool {return true}"),
        ]:
            with self.subTest(suffix=suffix):
                path = "modules/cart/usecases/create." + suffix
                self.diagram("modules/order/classes", f"' @file {path}\nclass CreateOrder {{\n{method}\n}}")
                self.write(path, good)
                self.ok()
                self.write(path, good.replace("execute", "other"))
                self.fails("execute")
                (self.root / path).unlink()

    def test_new_public_method_and_unclassified_module_source_are_reported(self):
        self.source()
        self.write("crates/order/src/usecases.rs", SOURCE.replace("fn helper", "pub fn helper"))
        self.fails("helper")
        self.write("crates/order/src/usecases.rs", SOURCE)
        self.write("crates/order/src/other/item.rs", "pub struct Outside;")
        self.fails("other/item.rs")

    def test_existing_unrelated_diagram_does_not_opt_in(self):
        self.root = self.root / "old-app"
        self.root.mkdir()
        self.cli()
        self.diagram("network", "a -> b")
        self.write("modules/auth/domain/user.py", "class User: pass")
        self.ok()
        self.assertEqual(self.hook("codex", "Stop", {}), {})

    def test_missing_wrong_file_or_unplanned_types_and_modules(self):
        self.fails("crates/order")
        self.source()
        self.ok()
        self.write("crates/order/src/usecases.rs", '// pub struct CreateOrder;\nconst X:&str = "struct CreateOrder;";')
        self.write("crates/order/src/api.rs", SOURCE)
        self.fails("crates/order/src/usecases.rs")
        self.write("crates/order/src/usecases.rs", SOURCE)
        self.write("crates/order/src/api.rs", "pub enum Extra { Ok }")
        self.fails("Extra")
        self.write("crates/order/src/api.rs", "")
        self.write("crates/other/src/lib.rs", "pub fn greet() {}")
        self.fails("crates/other")

    def test_rust_signature_visibility_and_trait_implementation(self):
        self.source()
        for old, new in [("pub fn", "fn"), ("u32", "u64"), ("-> bool", "-> u32"), ("execute", "run")]:
            with self.subTest(new=new):
                self.write("crates/order/src/usecases.rs", SOURCE.replace(old, new))
                self.fails("execute")
        self.write("crates/order/src/usecases.rs", SOURCE)
        self.write("crates/order/src/infra.rs", INFRA.replace("Store for ", ""))
        self.fails("Store")
        self.write("crates/order/src/infra.rs", INFRA.replace("id: u32", "id: u64"))
        self.fails("save")

    def test_undeclared_facade_dependency_and_incremental_deletion(self):
        self.source()
        self.write("crates/customer/src/lib.rs", "pub fn check() {}")
        self.write("crates/customer/Cargo.toml", '[package]\nname="customer"')
        self.write("crates/order/src/infra.rs", "use customer::check;\n" + INFRA)
        modules = COMPONENTS + '\ncomponent "crates/customer" as Customers'
        self.diagram("components", modules)
        self.fails("Customers")
        self.diagram("components", modules + "\nOrders ..> Customers")
        self.ok()
        self.git("init")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        (self.root / "crates/order/src/usecases.rs").unlink()
        self.fails("CreateOrder", "--changed", "HEAD")

    def test_python_members_and_private_helpers(self):
        self.diagram("components", 'component "modules/cart" as Cart')
        self.diagram("modules/order/classes", """' @file modules/cart/usecases/create.py
class CreateOrder {
  +limit: int
  +execute(id: int): bool
}""")
        self.diagram("modules/order/sequences/Place", "Buyer -> CreateOrder : execute(id)")
        path = "modules/cart/usecases/create.py"
        source = "class CreateOrder:\n    limit: int\n    def execute(self, id: int) -> bool: return True\n    def _extra(self): pass"
        self.write(path, source)
        self.ok()
        self.write(path, source.replace("limit: int", "limit: str"))
        self.fails("limit")
        self.write(path, source.replace("id: int", "id: str"))
        self.fails("execute")
        self.write(path, source + "\nclass Sneaky: pass")
        self.fails("Sneaky")
