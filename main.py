class Resident:
    def __init__(self, resident_id, name, expected_time):
        self.resident_id = resident_id
        self.name = name
        self.expected_time = expected_time
        self.contact_status = "Not Contacted"

    def display(self):
        print("Resident ID:", self.resident_id)
        print("Name:", self.name)
        print("Expected Check-in:", self.expected_time)
        print("Contact Status:", self.contact_status)


resident git status= Resident(101, "Rahul", "09:00 AM")
resident.display()